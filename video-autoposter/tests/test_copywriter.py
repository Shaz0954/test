import json
from types import SimpleNamespace as NS

import pytest

from autoposter import copywriter as cw
from autoposter.common import UserError

from .helpers import config, good_copy


def test_good_copy_passes():
    assert cw.problems(good_copy()) == []


@pytest.mark.parametrize("change, expected", [
    (lambda v: v[0].update(hook="Fire wheel 🔥"), "can't be drawn"),
    (lambda v: v[0].update(hook="one two three four five six seven eight nine ten"), "over"),
    (lambda v: v[1].update(hook=v[0]["hook"] + "!"), "too similar"),
    (lambda v: v[2]["tiktok"]["hashtags"].pop(), "exactly 5"),
    (lambda v: v[2]["tiktok"]["hashtags"].__setitem__(0, "#m3"), "exactly 5"),
    (lambda v: v[2]["tiktok"]["hashtags"].__setitem__(0, "#car mods"), "not a valid"),
    (lambda v: v[3]["instagram"].update(caption=v[3]["tiktok"]["caption"]), "too similar"),
    (lambda v: v[3]["instagram"].update(hashtags=list(v[1]["tiktok"]["hashtags"])), "same 5"),
    (lambda v: v[4]["youtube"].update(title="x" * 101), "YouTube title"),
    (lambda v: v[4]["youtube"].update(caption="wheel > stock"), "< or >"),
    (lambda v: v[4]["instagram"].update(caption="y" * 2200), "over 2200"),
    (lambda v: v[0]["tiktok"].update(caption="look #bmw"), "hashtags list"),
    (lambda v: v.pop(), "exactly 5 versions"),
    (lambda v: v[0].pop("instagram"), "missing a field"),
])
def test_bad_copy_is_caught(change, expected):
    copy = good_copy()
    change(copy["versions"])
    assert any(expected in p for p in cw.problems(copy))


def test_hook_from_an_earlier_video_is_rejected():
    assert any("earlier video" in p for p in cw.problems(good_copy(), used_hooks=["Wait for the wheel"]))


def test_prefix_leads_every_caption():
    assert cw.full_caption(good_copy(), 1, "tiktok", "Call us").startswith("Call us\n\nBe honest")


def _client(*replies):
    asked = []

    def create(**kw):
        asked.append(kw)
        stop, copy = replies[len(asked) - 1]
        return NS(stop_reason=stop, content=[NS(type="thinking"), NS(type="text", text=json.dumps(copy))])
    return NS(beta=NS(messages=NS(create=create))), asked


def test_claude_is_told_what_to_fix_and_retried():
    bad = good_copy()
    bad["versions"][0]["tiktok"]["hashtags"].pop()
    client, asked = _client(("end_turn", bad), ("schema_enforcement_failed", {}), ("end_turn", good_copy()))
    assert cw.write_copy(config(), "M3 wheel", [b"jpg"], [], client) == good_copy()
    assert "exactly 5 different hashtags" in asked[1]["messages"][0]["content"][-1]["text"]


def test_claude_giving_up_is_an_error_not_a_bad_post():
    bad = good_copy()
    bad["versions"].pop()
    with pytest.raises(UserError, match="after 3 tries"):
        cw.write_copy(config(), "M3 wheel", [], [], _client(*[("end_turn", bad)] * 3)[0])
    with pytest.raises(UserError, match="declined"):
        cw.write_copy(config(), "M3 wheel", [], [], _client(("refusal", {}))[0])
