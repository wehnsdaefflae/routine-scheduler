"""`copy_value` is `copy.deepcopy` for the data read models hold — the cached value's private
copy, reached without deepcopy's per-node dispatch. Each test here pins a way a cheaper copy
could be WRONG rather than merely slow: a shared container split into two, a cycle recursing
forever, an exotic leaf copied by the wrong protocol, a mutable leaf shared back into the cache.
"""

import copy

import pytest

from rsched.readmodels import memo


def _alias_shape(value):
    """The value's sharing structure: each container numbered on first sight, so two
    references to ONE object read as the same number and two equal-but-distinct objects do not.
    `deepcopy` preserves this exactly; a naive recursive copy does not.
    """
    seen: dict[int, int] = {}
    out: list[int] = []

    def walk(x):
        t = type(x)
        if t is not dict and t is not list:
            return
        if id(x) in seen:
            out.append(seen[id(x)])
            return
        seen[id(x)] = len(seen)
        out.append(seen[id(x)])
        for y in (x.values() if t is dict else x):
            walk(y)

    walk(value)
    return out


def test_a_container_reached_twice_is_copied_once_and_aliased_twice():
    """The item catalogue shares changelog rows between the items that cite them. Copying such
    a row once per citation is not deepcopy's result: the copy would hold equal-but-distinct
    objects, so a consumer mutating one would no longer see it through the other, and the
    payload would carry more rows than the value it claims to copy.
    """
    row = {"version": "0.1.0", "done": ["A"]}
    value = {"items": [{"id": "A", "addressed": [row]}, {"id": "B", "addressed": [row]}]}

    out = memo.copy_value(value)

    assert out == value
    assert out["items"][0]["addressed"][0] is out["items"][1]["addressed"][0]
    assert out["items"][0]["addressed"][0] is not row
    assert _alias_shape(out) == _alias_shape(copy.deepcopy(value)) == _alias_shape(value)


def test_a_cycle_terminates_and_closes_on_the_copy():
    """A self-referential value recurses forever through a copy that descends before it
    registers the container it is building. deepcopy terminates; so must this.
    """
    value: dict = {"n": 1}
    value["self"] = value
    value["kids"] = [value]

    out = memo.copy_value(value)

    assert out["self"] is out
    assert out["kids"][0] is out
    assert out is not value


def test_a_leaf_the_walk_does_not_know_is_copied_by_deepcopy_itself():
    """Read models are JSON, but the contract is deepcopy's result for ANY value — so a leaf
    with its own copying protocol is handed to deepcopy rather than shared by reference.
    """
    class Box:
        def __init__(self, items):
            self.items = items

    inner = Box([1, 2])
    out = memo.copy_value({"box": inner, "n": 1})

    assert isinstance(out["box"], Box)
    assert out["box"] is not inner
    assert out["box"].items == [1, 2] and out["box"].items is not inner.items


def test_a_subclass_of_dict_or_list_keeps_its_type():
    """The walk dispatches on EXACT type, so a dict/list subclass (a Counter, a payload class)
    must fall through to deepcopy instead of being flattened into a plain dict or list.
    """
    class Rows(list):
        pass

    class Index(dict):
        pass

    rows = Rows([{"id": "A"}])
    index = Index(a=1)
    out = memo.copy_value({"rows": rows, "index": index})

    assert type(out["rows"]) is Rows
    assert out["rows"] is not rows and out["rows"] == rows
    assert type(out["index"]) is Index
    assert out["index"] is not index and out["index"] == index


@pytest.mark.parametrize("value", [
    {"a": [1, "x", None, True, 2.5], "b": {"c": []}},
    [[{}], {"k": [None]}],
    "a bare string",
    None,
    42,
])
def test_the_copy_equals_deepcopys_and_shares_no_mutable_part(value):
    """The property every caller relies on: equal to deepcopy's result, and no dict or list
    shared with the original — a shared one would let a consumer mutate the cached value.
    """
    out = memo.copy_value(value)
    assert out == copy.deepcopy(value)

    originals: set[int] = set()

    def collect(x):
        t = type(x)
        if t is dict or t is list:
            if id(x) in originals:
                return
            originals.add(id(x))
            for y in (x.values() if t is dict else x):
                collect(y)

    collect(value)

    def check(x):
        t = type(x)
        if t is dict or t is list:
            assert id(x) not in originals, "the copy shares a mutable container with its source"
            for y in (x.values() if t is dict else x):
                check(y)

    check(out)


def test_a_memoized_hit_is_isolated_through_copy_value(tmp_path):
    """The end-to-end contract, through the memo rather than the helper: a caller that mutates
    what it got back — as the items handler does, stamping rows it serves — never reaches the
    cached value, whichever copy the memo uses.
    """
    memo.reset()
    f = tmp_path / "src.txt"
    f.write_text("v1", encoding="utf-8")
    shared = {"seen": False}

    v1 = memo.memoized("k", [f], lambda: {"rows": [shared], "also": shared})
    assert v1["rows"][0] is v1["also"], "the memo's copy dropped the value's own sharing"
    v1["rows"][0]["seen"] = True

    v2 = memo.memoized("k", [f], lambda: pytest.fail("recomputed instead of hitting the cache"))
    assert v2["rows"][0]["seen"] is False
    # The MISS path hands back the computed value itself and caches the copy, so the first
    # caller owns `fresh` outright — that is why the mutation above is visible in `shared` and
    # invisible in every later read. What is cached is isolated; what was computed is spent.
    assert shared["seen"] is True
    v3 = memo.memoized("k", [f], lambda: pytest.fail("recomputed instead of hitting the cache"))
    assert v3["rows"][0] is not v2["rows"][0], "two hits handed back the same mutable row"
