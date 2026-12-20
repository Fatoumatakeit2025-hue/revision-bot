from datetime import date

import pytest

from services.schedule import day_by_day

EXAM = date(2027, 1, 15)


def test_plan_a_sept_jours():
    plan = day_by_day(EXAM, 2, date(2027, 1, 8))
    activites = {j["days_left"]: j["activity"] for j in plan}
    assert len(plan) == 8
    assert activites[7] == "cards"
    assert activites[5] == "qcm"
    assert activites[3] == "mock"
    assert activites[1] == "express"
    assert activites[0] == "exam"


def test_minutes_par_jour():
    plan = day_by_day(EXAM, 1.5, date(2027, 1, 12))
    assert plan[0]["minutes"] == 90
    assert plan[-1]["minutes"] == 0


def test_dates_consecutives():
    plan = day_by_day(EXAM, 2, date(2027, 1, 10))
    assert plan[0]["date"] == date(2027, 1, 10)
    assert plan[-1]["date"] == EXAM


def test_examen_aujourd_hui():
    plan = day_by_day(EXAM, 2, EXAM)
    assert [j["activity"] for j in plan] == ["exam"]


def test_date_passee():
    with pytest.raises(ValueError):
        day_by_day(EXAM, 2, date(2027, 1, 16))


def test_un_seul_examen_blanc_et_une_seule_revision_express():
    activites = [j["activity"] for j in day_by_day(EXAM, 2, date(2026, 12, 1))]
    assert activites.count("mock") == 1
    assert activites.count("express") == 1