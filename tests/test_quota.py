import os
import tempfile
from datetime import date, timedelta

import pytest

from db.database import init_db
from services.quota import register_call, calls_today, QuotaExceeded


def make_path():
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    init_db(path)
    return path


def test_comptage_des_appels():
    path = make_path()
    today = date(2026, 11, 19)
    register_call(path, today, limit=3)
    register_call(path, today, limit=3)
    assert calls_today(path, today) == 2


def test_limite_atteinte():
    path = make_path()
    today = date(2026, 11, 19)
    for _ in range(3):
        register_call(path, today, limit=3)
    with pytest.raises(QuotaExceeded):
        register_call(path, today, limit=3)
    assert calls_today(path, today) == 3


def test_nouveau_jour_remet_le_compteur_a_zero():
    path = make_path()
    hier = date(2026, 11, 18)
    for _ in range(3):
        register_call(path, hier, limit=3)
    demain = hier + timedelta(days=1)
    assert calls_today(path, demain) == 0
    register_call(path, demain, limit=3)