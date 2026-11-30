from __future__ import annotations


def results(client, q, **kw):
    r = client.get("/api/symbols", params={"q": q, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_exact_then_prefix_then_name(client):
    ids = [x["id"] for x in results(client, "AAA")["results"]]
    assert ids[0] == "AAA"
    names = [x["id"] for x in results(client, "apple")["results"]]
    assert names == ["AAA"]  # matches the name "Alpha Apple Inc."


def test_delisted_and_reused_are_searchable_and_marked(client):
    r = {x["id"]: x for x in results(client, "CCC")["results"]}
    assert set(r) == {"CCC@2024-01-02", "CCC@2024-02-27"}
    assert r["CCC@2024-01-02"]["delisted"] and r["CCC@2024-01-02"]["delist_date"] == "2024-01-30"
    assert not r["CCC@2024-02-27"]["delisted"] and r["CCC@2024-02-27"]["lives"] == 2
    f = results(client, "FFF")["results"][0]
    assert f["delisted"] and f["successor_symbol"] == "GGG"


def test_nameless_and_hidden_types(client):
    assert results(client, "ZZZ")["results"][0]["name"] is None
    assert results(client, "No symbol")["total"] == 0  # row without a symbol is not in the catalogue


def test_limit_and_total(client):
    j = results(client, "A", limit=1)
    assert len(j["results"]) == 1 and j["total"] >= 1


def test_bad_queries(client):
    for params in ({}, {"q": ""}, {"q": "a" * 41}, {"q": "x;drop"}, {"q": "a", "limit": "0"}, {"q": "a", "limit": "26"},
                   {"q": "a", "limit": "x"}, {"q": "a", "extra": "1"}):
        r = client.get("/api/symbols", params=params)
        assert r.status_code == 422 and "code" in r.json()["error"], params


def test_securities_lookup_by_id_or_bare_symbol(client):
    j = client.get("/api/securities", params={"ids": "AAA,CCC,CCC@2024-02-27,NOPE"}).json()["results"]
    assert [r["query"] for r in j] == ["AAA", "CCC", "CCC@2024-02-27", "NOPE"]
    assert [len(r["matches"]) for r in j] == [1, 2, 1, 0]
    assert j[0]["matches"][0]["name"].startswith("Alpha")


def test_securities_lookup_is_capped_and_validated(client):
    assert client.get("/api/securities", params={"ids": ",".join(f"S{i}" for i in range(51))}).status_code == 422
    assert client.get("/api/securities", params={"ids": ""}).status_code == 422
    assert client.get("/api/securities", params={"ids": "a b"}).status_code == 422
