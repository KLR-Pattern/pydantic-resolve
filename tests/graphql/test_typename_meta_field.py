"""The ``__typename`` meta-field resolves end-to-end on the entity GraphQL path."""

import pytest
from pydantic import BaseModel

from pydantic_resolve import Entity, ErDiagram, mutation, query
from pydantic_resolve.graphql import GraphQLHandler


class ChildEntity(BaseModel):
    label: str


class EchoEntity(BaseModel):
    text: str
    child: ChildEntity | None = None
    children: list[ChildEntity] = []

    @query
    async def echo(cls, text: str) -> 'EchoEntity':
        return EchoEntity(text=text)

    @query
    async def echo_list(cls, text: str) -> list['EchoEntity']:
        return [EchoEntity(text=text), EchoEntity(text=text + '!')]

    @mutation
    async def set_text(cls, text: str) -> 'EchoEntity':
        return EchoEntity(text=text)


@pytest.fixture
def handler():
    return GraphQLHandler(ErDiagram(entities=[Entity(kls=EchoEntity), Entity(kls=ChildEntity)]))


@pytest.mark.asyncio
async def test_root_typename_query_and_mutation(handler):
    query_result = await handler.execute('{ __typename }')
    assert query_result == {'data': {'__typename': 'Query'}, 'errors': None}

    mutation_result = await handler.execute('mutation { __typename }')
    assert mutation_result == {'data': {'__typename': 'Mutation'}, 'errors': None}


@pytest.mark.asyncio
async def test_root_typename_mixes_with_groups(handler):
    result = await handler.execute(
        '{ __typename EchoEntity { echo(text: "hi") { text } } }'
    )
    assert result == {
        'data': {
            '__typename': 'Query',
            'EchoEntity': {'echo': {'text': 'hi'}},
        },
        'errors': None,
    }


@pytest.mark.asyncio
async def test_group_typename_only(handler):
    result = await handler.execute('{ EchoEntity { __typename } }')
    assert result == {
        'data': {'EchoEntity': {'__typename': 'EchoEntityQuery'}},
        'errors': None,
    }


@pytest.mark.asyncio
async def test_group_typename_mixes_with_methods(handler):
    result = await handler.execute(
        '{ EchoEntity { __typename echo(text: "hi") { text } } }'
    )
    assert result == {
        'data': {
            'EchoEntity': {
                '__typename': 'EchoEntityQuery',
                'echo': {'text': 'hi'},
            }
        },
        'errors': None,
    }


@pytest.mark.asyncio
async def test_mutation_group_typename(handler):
    result = await handler.execute(
        'mutation { EchoEntity { __typename set_text(text: "hi") { text } } }'
    )
    assert result == {
        'data': {
            'EchoEntity': {
                '__typename': 'EchoEntityMutation',
                'set_text': {'text': 'hi'},
            }
        },
        'errors': None,
    }


@pytest.mark.asyncio
async def test_entity_typename_on_object_and_list_results(handler):
    result = await handler.execute(
        '{ EchoEntity { echo(text: "hi") { __typename text } echo_list(text: "x") { __typename text } } }'
    )
    assert result == {
        'data': {
            'EchoEntity': {
                'echo': {'__typename': 'EchoEntity', 'text': 'hi'},
                'echo_list': [
                    {'__typename': 'EchoEntity', 'text': 'x'},
                    {'__typename': 'EchoEntity', 'text': 'x!'},
                ],
            }
        },
        'errors': None,
    }


@pytest.mark.asyncio
async def test_nested_entity_typename(handler):
    result = await handler.execute(
        '{ EchoEntity { echo(text: "hi") { __typename child { __typename label } children { __typename label } } } }'
    )
    assert result['errors'] is None
    echo = result['data']['EchoEntity']['echo']
    assert echo == {
        '__typename': 'EchoEntity',
        'child': None,
        'children': [],
    }


@pytest.mark.asyncio
async def test_typename_alias_is_allowed(handler):
    result = await handler.execute(
        '{ EchoEntity { echo(text: "hi") { t: __typename text } } }'
    )
    assert result == {
        'data': {
            'EchoEntity': {
                'echo': {'t': 'EchoEntity', 'text': 'hi'}
            }
        },
        'errors': None,
    }


@pytest.mark.asyncio
async def test_typename_not_selected_is_absent_and_no_internal_leak(handler):
    result = await handler.execute(
        '{ EchoEntity { echo(text: "hi") { text } } }'
    )
    assert result == {
        'data': {'EchoEntity': {'echo': {'text': 'hi'}}},
        'errors': None,
    }
    assert 'pydantic_resolve_typename' not in str(result)


@pytest.mark.asyncio
async def test_apollo_style_typename_injection_returns_full_data(handler):
    result = await handler.execute(
        """
        {
          __typename
          EchoEntity {
            __typename
            echo(text: "hi") {
              __typename
              text
            }
          }
        }
        """
    )
    assert result == {
        'data': {
            '__typename': 'Query',
            'EchoEntity': {
                '__typename': 'EchoEntityQuery',
                'echo': {'__typename': 'EchoEntity', 'text': 'hi'},
            },
        },
        'errors': None,
    }
