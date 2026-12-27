import pytest

from music_curator import preferences
from music_curator.errors import CuratorError


def test_inferences_wait_for_confirmation(curator):
    db = curator.db
    saved = preferences.save(db, "atmospheric textures", "sound", "prefer", source="ai_inferred")
    assert saved["status"] == "awaiting_confirmation" and saved["confidence"] == 0.5
    summary = preferences.summary(db)
    assert summary["prefer"] == [] and len(summary["awaiting_confirmation"]) == 1
    confirmed = preferences.update(db, saved["id"], confirm=True)
    assert confirmed["status"] == "active" and confirmed["confidence"] == 0.9
    assert preferences.summary(db)["prefer"][0]["statement"] == "atmospheric textures"


def test_repeating_updates_and_keeps_a_trail(curator):
    db = curator.db
    first = preferences.save(db, "Vocals", "vocals", "prefer")
    second = preferences.save(db, "vocals", "vocals", "avoid")
    assert first["id"] == second["id"] and second["polarity"] == "avoid"
    changes = preferences.listing(db, include_changes=True)[0]["changes"]
    assert [c["action"] for c in changes] == ["created", "updated"]
    assert changes[1]["before"]["polarity"] == "prefer"


def test_inference_cannot_overrule_the_user(curator):
    preferences.save(curator.db, "vocals", "vocals", "avoid")
    result = preferences.save(curator.db, "vocals", "vocals", "prefer", source="ai_inferred")
    assert result["polarity"] == "avoid" and "note" in result


def test_contexts_stay_separate(curator):
    db = curator.db
    preferences.save(db, "vocals", "vocals", "avoid", context="Working")
    preferences.save(db, "vocals", "vocals", "prefer")
    summary = preferences.summary(db, "working")
    assert summary["contexts"]["working"]["avoid"][0]["statement"] == "vocals"
    assert summary["prefer"][0]["statement"] == "vocals"
    assert preferences.summary(db, "evening")["contexts"] == {}


def test_deleting_forgets_completely(curator):
    saved = preferences.save(curator.db, "a very particular phrase", "other", "prefer")
    preferences.delete(curator.db, saved["id"])
    assert "very particular phrase" not in "\n".join(curator.db.conn.iterdump())
    with pytest.raises(CuratorError):
        preferences.get(curator.db, saved["id"])


def test_long_text_is_refused(curator):
    with pytest.raises(CuratorError) as caught:
        preferences.save(curator.db, "x" * 201, "other", "prefer")
    assert caught.value.code == "too_long"


def test_preferences_survive_a_restart(make_curator):
    preferences.save(make_curator().db, "slow openings", "energy", "prefer", context="evening")
    assert make_curator().profile("evening")["expressed_preferences"]["contexts"]["evening"]["prefer"]
