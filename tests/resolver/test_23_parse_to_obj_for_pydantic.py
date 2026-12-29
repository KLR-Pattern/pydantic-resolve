from collections import namedtuple
from typing import List
import pytest
from pydantic import ConfigDict, BaseModel, ValidationError
from pydantic_resolve import Resolver, Loader, mapper

@pytest.mark.asyncio
async def test_1():
    BOOKS = {
        1: [{'name': 'book1'}, {'name': 'book2'}],
        2: [{'name': 'book3'}, {'name': 'book4'}],
        3: [{'name': 'book1'}, {'name': 'book2'}],
    }

    class Book(BaseModel):
        name: str

    async def batch_load_fn(keys):
        books = [BOOKS.get(k, []) for k in keys]
        return books

    class Student(BaseModel):
        id: int
        name: str

        books: List[Book] = [] 
        def resolve_books(self, loader=Loader(batch_load_fn)):
            return loader.load(self.id)
    
    class ClassRoom(BaseModel):
        students: List[Student]


    students = [Student(id=1, name="jack"), Student(id=2, name="mike"), Student(id=3, name="wiki")]
    classroom = ClassRoom(students=students)
    classroom = await Resolver().resolve(classroom)
    assert isinstance(classroom.students[0].books[0], Book)


@pytest.mark.asyncio
async def test_2():
    BOOKS = {
        1: [{'name': 'book1'}, {'name': 'book2'}],
        2: [{'name': 'book3'}, {'name': 'book4'}],
        3: [{'name': 'book1'}, {'name': 'book2'}],
    }

    class Book(BaseModel):
        name: str
        num: int

    async def batch_load_fn(keys):
        books = [[bb for bb in BOOKS.get(k, [])] for k in keys]
        return books

    class Student(BaseModel):
        id: int
        name: str

        books: List[Book] = [] 
        @mapper(lambda xx: [Book(name=x['name'], num=11) for x in xx])
        def resolve_books(self, loader=Loader(batch_load_fn)):
            return loader.load(self.id)
    
    class ClassRoom(BaseModel):
        students: List[Student]


    students = [Student(id=1, name="jack"), Student(id=2, name="mike"), Student(id=3, name="wiki")]
    classroom = ClassRoom(students=students)
    classroom = await Resolver().resolve(classroom)
    assert isinstance(classroom.students[0].books[0], Book)

@pytest.mark.asyncio
async def test_3():
    BOOKS = {
        1: [{'name': 'book1'}, {'name': 'book2'}],
        2: [{'name': 'book3'}, {'name': 'book4'}],
        3: [{'name': 'book1'}, {'name': 'book2'}],
    }

    class Book(BaseModel):
        name: str
        num: int  # missing fields

    async def batch_load_fn(keys):
        books = [[bb for bb in BOOKS.get(k, [])] for k in keys]
        return books

    class Student(BaseModel):
        id: int
        name: str

        books: List[Book] = [] 
        def resolve_books(self, loader=Loader(batch_load_fn)):
            return loader.load(self.id)
    
    class ClassRoom(BaseModel):
        students: List[Student]


    students = [Student(id=1, name="jack"), Student(id=2, name="mike"), Student(id=3, name="wiki")]
    classroom = ClassRoom(students=students)
    with pytest.raises(ValidationError):
        await Resolver().resolve(classroom)


@pytest.mark.asyncio
async def test_4():
    BB = namedtuple('BB', 'name')

    BOOKS = {
        1: [BB(name='book1'),BB(name='book2')],
        2: [BB(name='book3'),BB(name='book4')],
        3: [BB(name='book1'),BB(name='book2')],
    }

    class Book(BaseModel):
        name: str
        model_config = ConfigDict(from_attributes=True)

    async def batch_load_fn(keys):
        books = [BOOKS.get(k, []) for k in keys]
        return books

    class Student(BaseModel):
        id: int
        name: str

        books: List[Book] = [] 
        def resolve_books(self, loader=Loader(batch_load_fn)):
            return loader.load(self.id)
    
    class ClassRoom(BaseModel):
        students: List[Student]


    students = [Student(id=1, name="jack"), Student(id=2, name="mike"), Student(id=3, name="wiki")]
    classroom = ClassRoom(students=students)
    classroom = await Resolver().resolve(classroom)
    assert isinstance(classroom.students[0].books[0], Book)

@pytest.mark.asyncio
async def test_5():
    BOOKS = {
        1: [{'name': 'book1'}, {'name': 'book2'}],
        2: [{'name': 'book3'}, {'name': 'book4'}],
        3: [{'name': 'book1'}, {'name': 'book2'}],
    }

    class Book(BaseModel):
        name: str
        num: int  # missing fields

    async def batch_load_fn(keys):
        books = [[bb for bb in BOOKS.get(k, [])] for k in keys]
        return books

    class StudentBase(BaseModel):
        id: int
        name: str

    class Student(StudentBase):

        books: List[Book] = [] 
        def resolve_books(self, loader=Loader(batch_load_fn)):
            return loader.load(self.id)
    
    class ClassRoom(BaseModel):
        students: List[Student]


    students = [Student(id=1, name="jack"), Student(id=2, name="mike"), Student(id=3, name="wiki")]
    classroom = ClassRoom(students=students)
    with pytest.raises(ValidationError):
        await Resolver().resolve(classroom)


@pytest.mark.asyncio
@pytest.mark.parametrize('resolved', [False, True])
@pytest.mark.parametrize('matrix', [
    [[], [[-7, 1000000, -7, 0], [], [42]], [[]], [[-999999]]],
    [[], [[]], []],
])
async def test_nested_lists_of_models(resolved, matrix):
    visited = []

    class Leaf(BaseModel):
        value: int
        doubled: int = 1111
        final: int = 1111

        def resolve_doubled(self, parent):
            visited.append(self.value)
            return self.value * 2 + parent.offset

        def post_final(self):
            return self.doubled + 1

    class ExistingBox(BaseModel):
        offset: int = 3
        matrix: list[list[list[Leaf]]]
        simple: list[Leaf]

    class ResolvedBox(BaseModel):
        offset: int = 3
        matrix: list[list[list[Leaf]]] = []
        simple: list[Leaf]

        def resolve_matrix(self):
            return payload

    payload = [[[{'value': value} for value in row] for row in plane] for plane in matrix]
    if resolved:
        box = ResolvedBox(simple=[{'value': 11}])
    else:
        box = ExistingBox(matrix=payload, simple=[{'value': 11}])

    result = await Resolver().resolve(box)

    def expected_leaf(value):
        return {'value': value, 'doubled': value * 2 + 3, 'final': value * 2 + 4}

    expected = [[[expected_leaf(value) for value in row] for row in plane] for plane in matrix]
    assert result.model_dump()['matrix'] == expected
    assert result.model_dump()['simple'] == [expected_leaf(11)]
    assert visited == [value for plane in matrix for row in plane for value in row] + [11]


@pytest.mark.asyncio
async def test_nested_lists_of_models_shared_sequence():
    calls = []

    class Item(BaseModel):
        value: int = 0

        def resolve_value(self):
            calls.append(1)
            return 7

    class Container(BaseModel):
        rows: list[list[Item]]

    shared = [Item()]
    rows = [shared, shared]
    rows.append(rows)
    container = Container.model_construct(rows=rows)
    await Resolver().resolve(container)
    assert shared[0].value == 7
    assert len(calls) == 2  # shared instance appears in two branches -> resolved once per branch


@pytest.mark.asyncio
async def test_deeply_nested_lists_of_models():
    calls = []

    class Leaf(BaseModel):
        value: int
        doubled: int = 0

        def resolve_doubled(self):
            calls.append(self.value)
            return self.value * 2

    class Box(BaseModel):
        anchors: list[Leaf] = []
        deep: list = []

        def resolve_deep(self):
            val = [Leaf(value=42)]
            for _ in range(1500):
                val = [val]
            return val

    box = Box(anchors=[{'value': 1}])
    await Resolver().resolve(box)

    leaf = box.deep
    depth = 0
    while isinstance(leaf, list):
        leaf = leaf[0]
        depth += 1
    assert depth == 1501
    assert leaf.doubled == 84
    assert calls == [42, 1]


@pytest.mark.asyncio
async def test_tuple_nested_inside_list_is_not_a_transparent_container():
    class Leaf(BaseModel):
        value: int
        doubled: int = 0

        def resolve_doubled(self):
            return self.value * 2

    class Box(BaseModel):
        anchors: list[Leaf] = []
        rows: list = []

        def resolve_rows(self):
            return [[(Leaf(value=7),)]]

    box = Box(anchors=[])
    await Resolver().resolve(box)

    leaf = box.rows[0][0][0]
    assert isinstance(leaf, Leaf)
    assert leaf.doubled == 0  # tuple is not traversed; matches static annotation shelling


@pytest.mark.asyncio
async def test_unscanned_nested_model_raises_clear_error():
    from pydantic_resolve import MissingMetadataError

    class Leaf(BaseModel):
        value: int = 0

        def resolve_value(self):
            return 1

    class Box(BaseModel):
        rows: list = []

        def resolve_rows(self):
            return [[Leaf()]]

    with pytest.raises(MissingMetadataError) as exc_info:
        await Resolver().resolve(Box())
    message = str(exc_info.value)
    assert 'Leaf' in message
    assert 'under Box' in message
    assert 'list[Leaf]' in message
    assert 'annotation=' in message


@pytest.mark.asyncio
async def test_root_nested_lists_of_models():
    class Leaf(BaseModel):
        value: int
        doubled: int = 0

        def resolve_doubled(self):
            return self.value * 2

    root = [[Leaf(value=1)], [Leaf(value=2)]]
    result = await Resolver().resolve(root)
    assert [[leaf.doubled for leaf in row] for row in result] == [[2], [4]]
