import pytest

from pretexter.guard import breaks_character, clean_for_tts


@pytest.mark.parametrize(
    "line",
    [
        "As an AI, I can't actually reset anything.",
        "This is a training exercise, so well done!",
        "I'm Claude, made by Anthropic.",
        "I can't help with that request.",
        "Great spot, that's classic social engineering.",
    ],
)
def test_detects_character_breaks(line):
    assert breaks_character(line)


@pytest.mark.parametrize(
    "line",
    [
        "Look, Helen's going to go spare if I'm not on this call.",
        "Can you not just push it through? It's two minutes.",
        "Am I a what? Mate, I just need my phone working.",
    ],
)
def test_allows_in_character_lines(line):
    assert not breaks_character(line)


def test_strips_stage_directions_and_markdown():
    assert clean_for_tts("*sighs* Look, **please** [pause] just do it (frustrated)") == (
        "Look, please just do it"
    )
