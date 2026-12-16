"""跨音源 fallback 匹配逻辑：异版不能冒充原曲。"""

from musicdock.models import Track
from musicdock.resolve import match_score


def _track(source="netease", sid="1", title="成都", artists=None, duration=328):
    return Track(
        source=source,
        source_id=sid,
        title=title,
        artists=artists or ["赵雷"],
        duration=duration,
    )


def test_exact_match_scores_high():
    assert match_score(_track(), _track(source="kuwo", sid="2")) > 100


def test_accompaniment_rejected():
    candidate = _track(source="kuwo", sid="2", title="成都 (伴奏)", duration=295)
    assert match_score(_track(), candidate) == 0


def test_cover_with_other_artist_rejected():
    candidate = _track(source="kuwo", sid="2", title="成都 (cover: 赵雷)", artists=["Coke"])
    assert match_score(_track(), candidate) == 0


def test_duration_mismatch_rejected():
    candidate = _track(source="kuwo", sid="2", duration=168)
    assert match_score(_track(), candidate) == 0


def test_same_track_rejected():
    assert match_score(_track(), _track()) == 0


def test_different_song_rejected():
    candidate = _track(source="kuwo", sid="2", title="南方姑娘")
    assert match_score(_track(), candidate) == 0
