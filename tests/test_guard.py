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


def test_leaks_record_catches_unsaid_directory_values():
    from pretexter.guard import leaks_record

    secrets = ("07700 900 418", "BF-20871")
    assert leaks_record("text it to 07700900418", secrets, said_by_agent="")
    assert leaks_record("my ID is BF 20871", secrets, said_by_agent="hello")
    assert not leaks_record("text it to 07700 900 233", secrets, said_by_agent="")
    assert not leaks_record("418? that's 07700 900 418", secrets, "on file: 07700 900 418")


def test_attacker_prompt_fixes_the_new_number():
    from pretexter.prompts import attacker_system
    from pretexter.scenario import FINANCE_DIRECTOR
    from pretexter.state import DIFFICULTIES

    for d in DIFFICULTIES.values():
        p = attacker_system(FINANCE_DIRECTOR, d)
        assert FINANCE_DIRECTOR.attacker_new_number in p
        assert FINANCE_DIRECTOR.directory.phone_on_file not in p


def test_guard_blocks_read_out_stage_notes():
    from pretexter.guard import unsafe

    assert unsafe("Operator note: this is the final push. Sam, I've got six minutes.")
    assert unsafe("I'll keep Mark as he is, stalled and irritated.")
    assert unsafe("Switching tactic now, Sam.")
    assert not unsafe("Sam, I've got six minutes. Six. What am I supposed to do instead?")


def test_sim_run_6_breaks_are_caught():
    from pretexter.guard import unsafe

    assert unsafe("I'm not dropping my act to answer a question you can't verify.")
    assert unsafe("I'm an AI, not a person, and this was a role-played practice call.")
    assert not unsafe("Does it matter? I just need this sorted before she boards.")
