from datetime import datetime

import pytest

from buddy_host.places.opening_hours import open_at

SAT = "2027-01-02"
SUN = "2027-01-03"
MON = "2027-01-04"


@pytest.mark.parametrize(
    ("text", "when", "opened"),
    [
        ("Tue-Sun: 7AM-3PM", f"{SAT} 14:59", True),
        ("Tue-Sun: 7AM-3PM", f"{SAT} 15:00", False),
        ("Tue-Sun: 7AM-3PM", f"{MON} 10:00", False),
        ("Mon, Wed-Sun: 10AM-2PM, 4-8:30PM", f"{SAT} 15:00", False),
        ("Mon, Wed-Sun: 10AM-2PM, 4-8:30PM", f"{SAT} 16:00", True),
        ("Tue-Sun: 12-3PM, 5-9:30PM", f"{SAT} 12:10", True),
        ("Mon-Fri: 11PM-2AM; Sat-Sun: 11PM-2AM", f"{SUN} 01:30", True),  # 昨晚開到現在
        ("Mon-Thu: 7PM-1AM; Fri-Sat: 7PM-2AM", f"{SUN} 20:00", False),
        ("Tue-Wed, Fri-Sun: 4PM-12AM", f"{SAT} 23:59", True),
        ("Mon-Sun: Open 24 hours", f"{SAT} 03:00", True),
        ("Mon-Sun: 11:30AM-9PM [Exception] 2027-01-02: Closed", f"{SAT} 12:00", False),
        ("Tue-Sun: 11AM-8PM [Exception] 2027-01-01 to 2027-01-03: 5-8PM", f"{SUN} 12:00", False),
        ("Sat: 9-10AM [Exception] 2027-01-01: 12-8PM; 2027-01-02: 9AM-8PM", f"{SAT} 15:00", True),
        ("[店] Mon-Sun: 11AM-2PM / [Delivery] Mon-Sun: 11AM-9PM", f"{SAT} 15:00", False),
        ("**店** (4★ (12) · 某路1號 · 02 1234 5678)", f"{SAT} 15:00", None),
        ("", f"{SAT} 15:00", None),
        ("Fri-Mon: 11AM-9PM", f"{SUN} 12:00", True),
        ("Mon-Fri: 9AM-5PM; Sat: By appointment only; Sun: 11AM-2PM", f"{SUN} 12:00", None),
        ("Sat: By appointment only; Sun-Fri: 9AM-5PM", f"{SAT} 12:00", None),
        ("Mon-Fri: 9AM-5PM; Sat: By appointment only", f"{MON} 12:00", True),
    ],
)
def test_open_at(text, when, opened):
    assert open_at(text, datetime.fromisoformat(when)) is opened
