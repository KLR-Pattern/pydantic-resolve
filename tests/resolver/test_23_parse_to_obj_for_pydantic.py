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
    class Item(BaseModel):
        value: int = 0

        def resolve_value(self):
            return 7

    class Container(BaseModel):
        rows: list[list[Item]]

    shared = [Item()]
    rows = [shared, shared]
    rows.append(rows)
    container = Container.model_construct(rows=rows)
    await Resolver().resolve(container)
    assert shared[0].value == 7
