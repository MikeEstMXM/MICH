"""The shared API examples (`api-examples/`, repo root): each private answer the pages depend on is built here from fixed synthetic
inputs and must equal its committed example. The web tests load the same files and check them against their TypeScript types.

A failure means the API and its example disagree. If the API change is meant: `just examples` rewrites the files and shows the diff,
and the page must follow (`web/CLAUDE.md`, "Adding a private feature"). If it is not meant, fix the API. Never edit a result to make it pass.
"""
from __future__ import annotations

import difflib

import pytest

from .. import examples_kit as kit

REGEN = "run `just examples` (repo root) to rewrite the examples from the API and see the diff"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return kit.build_all(tmp_path_factory.mktemp("examples"))


def test_the_examples_folder_is_there_and_every_file_is_built_by_the_kit():
    """The Docker test image copies the folder to /api-examples; a file nobody builds (and `pending.txt` does not list), or a name with no file, fails here."""
    assert kit.EXAMPLES.is_dir(), f"{kit.EXAMPLES} is missing: the test build must be able to see the repo's api-examples/ folder"
    wanted, pending = set(kit.NAMES), kit.pending()
    assert not pending & wanted, f"built by the kit now, so take them off api-examples/pending.txt: {sorted(pending & wanted)}"
    assert kit.on_disk() == wanted | pending, (f"files and kit disagree: only on disk {sorted(kit.on_disk() - wanted - pending)} (build it in tests/examples_kit.py, or list it in "
                                               f"api-examples/pending.txt until you do), only in the kit or pending.txt {sorted((wanted | pending) - kit.on_disk())}")


@pytest.mark.parametrize("name", kit.NAMES)
def test_the_api_answers_what_the_example_says(built, name):
    if name in kit.WORKER_EXAMPLES and not kit.worker_kit.AVAILABLE:
        pytest.skip("worker/ is not in this tree (the API's Docker test image): the composer's run examples are checked where it is")
    want = kit.dumps(kit.load_example(name))
    got = kit.dumps(built[name])
    if want != got:
        diff = "".join(list(difflib.unified_diff(want.splitlines(True), got.splitlines(True), f"{name}.json (the example)", f"{name} (the API now)", n=2))[:60])
        pytest.fail(f"the API no longer answers like api-examples/{name}.json:\n{diff}\n{REGEN}", pytrace=False)


def test_an_example_has_the_envelope_and_says_how_it_was_asked(built):
    for name, ex in built.items():
        assert set(ex) in ({"request", "status", "body"}, {"request", "sent", "status", "body"}), name
        method, path = ex["request"].split(" ", 1)
        assert method in ("GET", "POST", "DELETE") and path.startswith("/api/options/"), name
        assert (method == "POST") == ("sent" in ex), name


def test_no_example_carries_real_data(built):
    """Made-up everything: no email, key, token or real price. (The synthetic world has none; this catches a leak from a rig change.)"""
    text = " ".join(kit.dumps(ex) for ex in built.values())
    for needle in ("@", "BEGIN", "eyJ", "ALPACA", "PK", "cloudflare"):
        assert needle not in text, needle
