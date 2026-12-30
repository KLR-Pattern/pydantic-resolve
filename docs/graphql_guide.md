---
description: Generate a full GraphQL schema from your ERD and execute queries through GraphQLHandler. The same relationship graph that powers AutoLoad also powers GraphQL — a reuse layer, not a separate data-assembly system.
---

# GraphQL Guide

[中文版](./graphql_guide.zh.md)

Once an ERD is in place, GraphQL becomes a reuse layer. The same relationship graph that powers `AutoLoad` can also generate a full GraphQL schema and execute queries.

```mermaid
flowchart LR
    ERD["ERD<br/>(entities + relationships)"] --> AutoLoad
    ERD --> GraphQL["GraphQL Schema"]
    GraphQL --> Handler["GraphQLHandler"]
    Handler --> Client["Client Queries"]
```

## Goal

You have an ERD with entities and relationships. You want to query them with GraphQL — no extra schema definitions, no extra resolvers:

```graphql
{
    SprintEntity {
        get_all {
            id
            name
            tasks {
                id
                title
                owner { id name }
            }
        }
    }
}
```

Result:

```json
{
    "SprintEntity": {
        "get_all": [
            {
                "id": 1, "name": "Sprint 24",
                "tasks": [
                    {"id": 10, "title": "Design docs", "owner": {"id": 7, "name": "Ada"}},
                    {"id": 11, "title": "Refine examples", "owner": {"id": 8, "name": "Bob"}}
                ]
            },
            {
                "id": 2, "name": "Sprint 25",
                "tasks": [
                    {"id": 12, "title": "Write tests", "owner": {"id": 7, "name": "Ada"}}
                ]
            }
        ]
    }
}
```

The ERD drives both the schema generation and the data resolution.

## Step 1: Define Entities with Queries

Use the `@query` decorator to add root entry points. Operations are grouped by entity: the method becomes a field on the `{Entity}Query` group type, named verbatim (e.g., `SprintEntity.get_all` is queried as `{ SprintEntity { get_all {} } }`):

```python
from pydantic import BaseModel
from pydantic_resolve import Relationship, base_entity, build_list, build_object, query


USERS = {
    7: {"id": 7, "name": "Ada"},
    8: {"id": 8, "name": "Bob"},
}

TASKS = [
    {"id": 10, "title": "Design docs", "sprint_id": 1, "owner_id": 7},
    {"id": 11, "title": "Refine examples", "sprint_id": 1, "owner_id": 8},
    {"id": 12, "title": "Write tests", "sprint_id": 2, "owner_id": 7},
]

SPRINTS = [
    {"id": 1, "name": "Sprint 24"},
    {"id": 2, "name": "Sprint 25"},
]


async def user_loader(user_ids: list[int]):
    users = [USERS.get(uid) for uid in user_ids]
    return build_object(users, user_ids, lambda u: u.id)


async def task_loader(sprint_ids: list[int]):
    tasks = [t for t in TASKS if t["sprint_id"] in sprint_ids]
    return build_list(tasks, sprint_ids, lambda t: t["sprint_id"])


BaseEntity = base_entity()


class UserEntity(BaseModel, BaseEntity):
    id: int
    name: str


class TaskEntity(BaseModel, BaseEntity):
    __relationships__ = [
        Relationship(fk='owner_id', target=UserEntity, name='owner', loader=user_loader)
    ]
    id: int
    title: str
    owner_id: int


class SprintEntity(BaseModel, BaseEntity):
    __relationships__ = [
        Relationship(fk='id', target=list[TaskEntity], name='tasks', loader=task_loader)
    ]
    id: int
    name: str

    @query  # (1)
    async def get_all(cls, limit: int = 20) -> list['SprintEntity']:
        return [SprintEntity(**s) for s in SPRINTS[:limit]]


diagram = BaseEntity.get_diagram()
```

1.  `@query` marks this method as a GraphQL root query. It becomes the `get_all` field on the `SprintEntityQuery` group type.

## Step 2: Execute Queries

```python
from pydantic_resolve.graphql import GraphQLHandler

handler = GraphQLHandler(diagram)  # (1)

result = await handler.execute("""  # (2)
{
    SprintEntity {
        get_all {
            id
            name
            tasks {
                id
                title
                owner {
                    id
                    name
                }
            }
        }
    }
}
""")

print(result)
# {'data': {'SprintEntity': {'get_all': [
#     {'id': 1, 'name': 'Sprint 24', 'tasks': [
#         {'id': 10, 'title': 'Design docs', 'owner': {'id': 7, 'name': 'Ada'}},
#         {'id': 11, 'title': 'Refine examples', 'owner': {'id': 8, 'name': 'Bob'}},
#     ]},
#     {'id': 2, 'name': 'Sprint 25', 'tasks': [
#         {'id': 12, 'title': 'Write tests', 'owner': {'id': 7, 'name': 'Ada'}},
#     ]},
# ]}}, 'errors': None}
```

1.  `GraphQLHandler` generates a GraphQL schema from the ERD and wires up resolvers.
2.  `handler.execute()` parses the query, resolves via the same `Resolver` + DataLoader batching.

## Mutations

Use the `@mutation` decorator for write operations:

```python
from pydantic_resolve import mutation

class SprintEntity(BaseModel, BaseEntity):
    id: int
    name: str

    @mutation
    async def create(cls, name: str) -> 'SprintEntity':
        sprint = await db.create_sprint(name=name)
        return SprintEntity.model_validate(sprint)
```

Execute:

```python
result = await handler.execute("""
mutation {
    sprintEntityCreate(name: "Sprint 26") {
        id
        name
    }
}
""")
```

## External Configuration with QueryConfig / MutationConfig

`@query` and `@mutation` bind root fields directly to entity classes. If you prefer to keep query/mutation logic separate — or your functions live in a different module — use `QueryConfig` and `MutationConfig`.

### QueryConfig

```python
from pydantic_resolve import QueryConfig

QueryConfig(
    method: Callable,           # async function, first arg is `cls`
    name: str | None = None,    # Override for method-name part of the operation
    description: str | None = None,  # Field description in schema
)
```

Operations are grouped by entity and the field name is the verbatim method name: `SprintEntity.get_all` is queried as `{ SprintEntity { get_all {} } }`. The `name` parameter overrides that field name: `name='sprints'` → `{ SprintEntity { sprints {} } }`.

```python
async def get_all_sprints(cls, limit: int = 20) -> list[SprintEntity]:
    return [SprintEntity(**s) for s in SPRINTS[:limit]]

async def get_sprint_by_id(cls, id: int) -> SprintEntity | None:
    return SprintEntity(**SPRINTS.get(id, {}))
```

### MutationConfig

```python
from pydantic_resolve import MutationConfig

MutationConfig(
    method: Callable,           # async function, first arg is `cls`
    name: str | None = None,    # Override for method-name part of the operation
    description: str | None = None,  # Field description in schema
)
```

```python
async def create_sprint(cls, name: str) -> SprintEntity:
    sprint = await db.create_sprint(name=name)
    return SprintEntity.model_validate(sprint)
```

### Wiring into ErDiagram

Attach configs to an `Entity` inside `ErDiagram`:

```python
from pydantic_resolve import Entity, ErDiagram

diagram = ErDiagram(entities=[
    Entity(
        kls=SprintEntity,
        relationships=[...],
        queries=[
            QueryConfig(method=get_all_sprints),          # → SprintEntity { get_all_sprints {} }
            QueryConfig(method=get_sprint_by_id, name='sprint'),  # → SprintEntity { sprint {} }
        ],
        mutations=[
            MutationConfig(method=create_sprint),         # → sprintEntityCreateSprint
        ],
    ),
])
```

### Decorator vs Config: When to Use Which

| Aspect | `@query` / `@mutation` | `QueryConfig` / `MutationConfig` |
|--------|----------------------|----------------------------------|
| Definition location | Inside entity class | Outside, in any module |
| Coupling | Tight (query lives with entity) | Loose (query lives separately) |
| Multiple queries per entity | One method each | List of configs |
| Use case | Simple projects, colocation preferred | Shared entities, multi-module projects |

## GraphQLHandler

```python
from pydantic_resolve.graphql import GraphQLHandler

handler = GraphQLHandler(
    er_diagram=diagram,
    enable_from_attribute_in_type_adapter=False,  # optional
)

result = await handler.execute(query_string)
```

| Parameter | Type | Description |
|-----------|------|-------------|
| `er_diagram` | `ErDiagram` | The ERD to generate schema from |
| `enable_from_attribute_in_type_adapter` | `bool` | Enable Pydantic `from_attributes` mode |

## Integration with FastAPI

Serve GraphQL alongside REST endpoints:

```python
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from pydantic_resolve.graphql import GraphQLHandler

app = FastAPI()
handler = GraphQLHandler(diagram)


@app.get("/graphql", response_class=HTMLResponse)
async def graphiql_playground():
    return handler.get_graphiql_html()


@app.post("/graphql")
async def graphql_endpoint(request: Request):
    body = await request.json()
    query = body.get("query", "")
    result = await handler.execute(query)
    return result
```

`GET /graphql` serves an interactive GraphiQL IDE with schema explorer and query history. `POST /graphql` handles query execution.

Standard meta-fields are supported on the entity GraphQL path: `__typename` resolves on any selection set (root, entity group, entity DTO, nested entity, and paginated result/pagination types), so clients that inject `__typename` (Apollo, Relay) work out of the box; `__schema` / `__type` at the query root request introspection.

To use a different path:

```python
handler.get_graphiql_html(endpoint="/api/graphql", title="My API")
```

## Request Context

Pass request-scoped data (e.g., user ID from JWT) into query methods via `handler.execute(query, context=...)`.

### Passing context from FastAPI

```python
@app.post("/graphql")
async def graphql_endpoint(request: Request):
    body = await request.json()
    query = body.get("query", "")

    user_id = decode_jwt(request.headers.get("Authorization", ""))
    context = {"user_id": user_id}

    result = await handler.execute(query, context=context)
    return result
```

### Receiving context in query methods

Add a `context` parameter to any `@query` or `@mutation` method. The parameter is **hidden from the GraphQL schema** — clients never see it.

```python
async def get_my_tasks(limit: int = 10, context: dict = None) -> list[TaskEntity]:
    user_id = context['user_id']
    return await fetch_tasks_by_owner(user_id, limit)

Entity(
    kls=TaskEntity,
    queries=[
        QueryConfig(method=get_my_tasks, name='my_tasks'),
    ],
)
```

Clients query this as a normal field — no `context` argument in the query:

```graphql
{
    taskEntityMyTasks(limit: 5) { id title }
}
```

### Context in DataLoaders

The same `context` dict is forwarded to the internal `Resolver(context=...)`, which injects it into class-based DataLoaders that declare a `_context` attribute:

```python
from aiodataloader import DataLoader

class TaskByOwnerLoader(DataLoader):
    _context: dict  # injected by Resolver

    async def batch_load_fn(self, sprint_ids):
        user_id = self._context['user_id']
        tasks = await db.query(Task).filter(
            Task.sprint_id.in_(sprint_ids),
            Task.owner_id == user_id,
        ).all()
        return build_list(tasks, sprint_ids, lambda t: t.sprint_id)
```

> Function-based loaders (plain async functions) cannot receive context. Use a class-based DataLoader when you need access to request-scoped data.

## Pagination

When a one-to-many relationship has an `order_by` defined on the ORM model, you can enable limit/offset pagination for all list fields.

### Enabling Pagination

Set `enable_pagination=True` on both the handler and the schema builder:

```python
handler = GraphQLHandler(
    diagram,
    enable_from_attribute_in_type_adapter=True,
    enable_pagination=True,
)
schema_builder = SchemaBuilder(diagram, enable_pagination=True)
```

Prerequisite: every one-to-many ORM relationship must have `order_by` configured. Otherwise `GraphQLHandler` raises a `ValueError` at startup.

```python
class AuthorOrm(Base):
    articles: Mapped[list["ArticleOrm"]] = relationship(
        back_populates="author",
        order_by="ArticleOrm.id",  # required for pagination
    )
```

### Schema Changes

When pagination is enabled, one-to-many fields gain `limit` and `offset` arguments and return a `Result` type instead of a plain list:

Before (no pagination):

```graphql
type AuthorEntity {
  articles: [ArticleEntity!]!
}
```

After (pagination enabled):

```graphql
type AuthorEntity {
  articles(limit: Int, offset: Int): ArticleEntityResult!
}

type ArticleEntityResult {
  items: [ArticleEntity!]!
  pagination: Pagination!
}

type Pagination {
  has_more: Boolean!
  total_count: Int
}
```

### Basic Query

```graphql
{
  authorEntityAuthors {
    id
    name
    articles(limit: 10, offset: 0) {
      items {
        id
        title
      }
      pagination {
        has_more
        total_count
      }
    }
  }
}
```

Response:

```json
{
  "articles": {
    "items": [
      {"id": 1, "title": "Article 1"},
      {"id": 2, "title": "Article 2"}
    ],
    "pagination": {
      "has_more": true,
      "total_count": 5
    }
  }
}
```

### Nested Pagination

Each level can paginate independently, and pagination works correctly per parent entity:

```graphql
{
  authorEntityAuthors {
    id
    articles(limit: 2) {
      items {
        id
        title
        comments(limit: 1) {
          items { text }
          pagination { total_count has_more }
        }
      }
      pagination { total_count has_more }
    }
  }
}
```

### Pagination Through Many-to-One

Pagination parameters also propagate through many-to-one relationships:

```graphql
{
  authorEntityAuthors {
    articles(limit: 1) {
      items {
        title
        author {
          articles(limit: 1) {
            items { id title }
            pagination { total_count }
          }
        }
      }
    }
  }
}
```

### Page Size Configuration

`Relationship` supports `default_page_size` and `max_page_size`:

- `default_page_size` (default: 20) — used when `limit` is omitted
- `max_page_size` (default: 100) — caps the effective limit

These values are auto-populated when using `build_relationship()` from ORM integration.

### Pagination Field Selection

The `pagination` field supports partial selection:

| Query | Result |
|-------|--------|
| `pagination { has_more }` | Only `has_more` |
| `pagination { total_count }` | Only `total_count` |
| `pagination { has_more total_count }` | Both fields |
| Omit `pagination` entirely | Only `items` is returned |

## How It Works

1.  `GraphQLHandler` generates a GraphQL schema from the ERD entities and relationships.
2.  Each `Relationship` becomes a GraphQL field with automatic resolution.
3.  Root queries come from `@query` decorators or `QueryConfig`.
4.  The handler uses the same `Resolver` and DataLoader batching internally.

```mermaid
flowchart TB
    Q["Client Query<br/>{ SprintEntity { get_all { tasks { owner } } } }"]
    P["Query Parser"]
    R["Resolver + DataLoader"]
    D["DataLoader batch calls"]

    Q --> P
    P --> R
    R --> D
    D --> R
    R --> Q
```

## Next

Continue to [MCP Service](./mcp_service.md) to expose GraphQL APIs to AI agents.
