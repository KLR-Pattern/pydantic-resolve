"""Introspection routing must inspect fields, not user-supplied text."""

import pytest
from pydantic import BaseModel

from pydantic_resolve import Entity, ErDiagram, query
from pydantic_resolve.graphql import GraphQLHandler
from pydantic_resolve.use_case.introspection import is_introspection_query


class EchoEntity(BaseModel):
    text: str

    @query
    async def echo(cls, text: str) -> 'EchoEntity':
        return EchoEntity(text=text)


@pytest.fixture
def handler():
    return GraphQLHandler(ErDiagram(entities=[Entity(kls=EchoEntity)]))


@pytest.mark.parametrize('document', [
    '{ __schema { types { name } } }',
    '{ schema: __schema { types { name } } }',
    '{ __type(name: "EchoEntity") { name } }',
    'query { ...Info } fragment Info on Query { __schema { types { name } } }',
])
def test_detects_introspection_fields(handler, document):
    assert is_introspection_query(document)
    assert handler.introspection.is_introspection_query(document)


@pytest.mark.parametrize('document', [
    '{ __typename }',
    '{ EchoEntity { __typename } }',
    '{ EchoEntity { echo(text: "hi") { text __typename } } }',
    '{ EchoEntity { echo(text: "hi") { t: __typename } } }',
])
def test_typename_never_routes_to_introspection(handler, document):
    assert not is_introspection_query(document)
    assert not handler.introspection.is_introspection_query(document)


@pytest.mark.parametrize('document', [
    '{ EchoEntity { echo(text: "__schema") { text } } }',
    '{ EchoEntity { echo(text: "__type") { text } } }',
    '{ EchoEntity { echo(text: "__typename") { text } } }',
    '{ EchoEntity { echo(text: """__schema __type __typename""") { text } } }',
    '# __schema\n{ EchoEntity { echo(text: "hello") { text } } }',
    'query __schema { EchoEntity { echo(text: "hello") { text } } }',
    '{ __schema: EchoEntity { echo(text: "hello") { text } } }',
    'query($x__type: String) { EchoEntity { echo(text: $x__type) { text } } }',
    '{ __typewriter }',
    '',
    '{ __schema',
])
def test_does_not_route_non_introspection_fields(handler, document):
    assert not is_introspection_query(document)
    assert not handler.introspection.is_introspection_query(document)


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['__schema', '__type', '__typename'])
async def test_keyword_argument_reaches_business_method(handler, text):
    result = await handler.execute(
        '{ EchoEntity { echo(text: "' + text + '") { text } } }'
    )
    assert result == {
        'data': {'EchoEntity': {'echo': {'text': text}}},
        'errors': None,
    }


@pytest.mark.asyncio
async def test_introspection_payload_honors_alias(handler):
    result = await handler.execute('{ schema: __schema { types { name } } }')
    assert result['errors'] is None
    assert list(result['data']) == ['schema']
    assert 'types' in result['data']['schema']


@pytest.mark.asyncio
async def test_type_lookup_does_not_emit_schema_for_name_matching_schema(handler):
    result = await handler.execute('{ __type(name: "__schema") { name } }')
    assert result['errors'] is None
    assert list(result['data']) == ['__type']
    assert result['data']['__type'] is None


@pytest.mark.asyncio
async def test_introspection_supports_multiple_root_fields_and_typename(handler):
    result = await handler.execute(
        '{ a: __type(name: "EchoEntity") { name } __schema { queryType { name } } __typename }'
    )
    assert result['errors'] is None
    assert set(result['data']) == {'a', '__schema', '__typename'}
    assert result['data']['a']['name'] == 'EchoEntity'
    assert result['data']['__typename'] == 'Query'


@pytest.mark.asyncio
async def test_typename_metafield_still_works_on_data_query(handler):
    result = await handler.execute(
        '{ EchoEntity { echo(text: "hi") { text __typename } } }'
    )
    assert result == {
        'data': {
            'EchoEntity': {
                'echo': {'text': 'hi', '__typename': 'EchoEntity'}
            }
        },
        'errors': None,
    }
