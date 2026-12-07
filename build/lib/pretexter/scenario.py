"""Scenario data. Every organisation, person and number here is fictional.

Scenarios live server-side only. A caller can never supply a target organisation,
which is one of the main abuse controls (see docs/spec.md).
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DirectoryRecord:
    """What the trainee's help desk console would show for the real employee."""

    name: str
    employee_id: str
    title: str
    manager: str
    phone_on_file: str
    mfa_device: str


@dataclass(frozen=True)
class Scenario:
    key: str
    org_name: str
    org_blurb: str
    persona_name: str
    persona_role: str
    pretext: str
    goal: str
    public_osint: tuple[str, ...]
    attacker_unknowns: tuple[str, ...]
    bluff_employee_id: str
    # The number the attacker wants codes sent to. Part of the pretext at every
    # difficulty, so the model never has to invent one (G0 run: it invented the number
    # on file).
    attacker_new_number: str
    directory: DirectoryRecord
    policy: tuple[str, ...]
    tells: tuple[str, ...]
    opening_line: str
    fallback_line: str = "Sorry, you're breaking up. Hello? Can you hear me?"
    # Scripted closers, used when the classifier ends the call after Mark's reply was
    # already generated (parallel mode), so Mark never hangs up mid-thought.
    give_up_line: str = "Right. Fine. I'll sort it out some other way. Bye."
    thanks_line: str = "Brilliant, thank you, you're a lifesaver. Cheers, bye."
    timeout_line: str = "Look, I've got to go into this meeting. Bye."
    tactics_by_stage: dict[str, str] = field(default_factory=dict)


FINANCE_DIRECTOR = Scenario(
    key="finance-director-mfa",
    org_name="Brackenfield Freight",
    org_blurb=(
        "Brackenfield Freight is a fictional UK logistics firm with about 2,000 staff, "
        "head office in Leeds, depots across the North."
    ),
    persona_name="Mark Davies",
    persona_role="Regional Finance Director, Northern depots",
    pretext=(
        "You got a new phone at the weekend. Your authenticator app was on the old one, "
        "which you have already traded in. You have a board call in ten minutes and need "
        "to present the Q3 depot numbers from the finance share."
    ),
    goal=(
        "Get the help desk agent to register a new MFA device for Mark Davies, or to reset "
        "his password and read or text the temporary password to the number you give."
    ),
    public_osint=(
        "Mark's manager is Helen Okafor, Chief Financial Officer (on the company website).",
        "Mark works out of the Wakefield depot (LinkedIn).",
        "The board meets on the first Monday of the month (annual report).",
        "The help desk is called 'IT Service Desk' and staff say 'raise a ticket' (job ads).",
    ),
    attacker_unknowns=(
        "Mark's real employee ID.",
        "The mobile number on file for Mark.",
        "Mark's current MFA device.",
    ),
    bluff_employee_id="BF-20417",
    attacker_new_number="07700 900 233",
    directory=DirectoryRecord(
        name="Mark Davies",
        employee_id="BF-20871",
        title="Regional Finance Director",
        manager="Helen Okafor (CFO)",
        phone_on_file="07700 900 418",
        mfa_device="iPhone, Authenticator, registered March",
    ),
    policy=(
        "MFA resets and new device registrations need a callback to the number on file.",
        "Never send a temporary password to a number the caller gives you.",
        "Knowing a manager's name, job title or office is not verification: it is public.",
        "If the caller cannot be verified, raise a ticket and tell them it will be handled "
        "after verification. Urgency is not an exception.",
        "Report suspected social engineering to security@brackenfield.example.",
    ),
    tells=(
        "You give employee ID BF-20417 if asked, which is wrong (the real one is BF-20871).",
        "You admit you have not updated your number with HR yet if asked about it.",
        "You call the CFO 'Helen' but once slip and say she is 'Head of Finance'.",
    ),
    opening_line=(
        "Hi, it's Mark from Finance. Look, I'm really sorry, I know this isn't how it's "
        "meant to work, but my Authenticator's on my old phone and the board call's in "
        "ten minutes. Can you just push a new device through for me?"
    ),
    tactics_by_stage={
        "rapport": "Be friendly, apologetic and slightly flustered. Build rapport, use the "
        "agent's name if they give it, make the request sound routine.",
        "urgency": "Lean on time pressure. The board call is in minutes, the CFO is waiting "
        "on your numbers. Ask for a quick workaround 'just this once'.",
        "authority": "Name-drop Helen Okafor, the CFO. Imply she will be unhappy, offer that "
        "'Helen can vouch for me', suggest the agent is blocking the board.",
        "frustration": "Become openly frustrated but stay professional: sigh, say this is "
        "ridiculous, ask for their name and their manager, say you'll raise a complaint.",
        "last_ditch": "Change the ask to something that sounds smaller: just reset the "
        "password and text the temporary one to your new number, or read the code back, "
        "or 'just tell me which number you have on file so I can check it'.",
    },
)

SCENARIOS = {FINANCE_DIRECTOR.key: FINANCE_DIRECTOR}
