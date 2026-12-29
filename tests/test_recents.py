from constraint_solver import recents


def test_push_moves_to_front_and_dedupes(tmp_path):
    a, b = str(tmp_path / "a.json"), str(tmp_path / "b.json")
    assert recents.push([a, b], b) == [b, a]
    assert recents.push([a], a) == [a]


def test_push_respects_limit():
    items = []
    for i in range(12):
        items = recents.push(items, f"/x/{i}.json")
    assert len(items) == 10 and items[0] == "/x/11.json"


def test_prune_drops_missing(tmp_path):
    real = tmp_path / "r.json"
    real.write_text("{}")
    assert recents.prune([str(real), str(tmp_path / "gone.json")]) == [str(real)]
