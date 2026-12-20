import json
import random

from services.qcm import generate_qcm, parse_qcm


class FakeClient:
    """Imite le client de l'IA sans appeler Internet."""

    def __init__(self, text):
        self.text = text
        self.chat = self
        self.completions = self

    def create(self, **kwargs):
        message = type("Message", (), {"content": self.text})()
        choice = type("Choice", (), {"message": message})()
        return type("Response", (), {"choices": [choice]})()


VALIDE = {
    "question": "Quel protocole est fiable ?",
    "options": ["TCP", "UDP", "ICMP", "ARP"],
    "answer_index": 0,
}


def test_qcm_valide():
    assert parse_qcm(json.dumps([VALIDE])) == [VALIDE]


def test_json_invalide():
    assert parse_qcm("pas du json") == []


def test_moins_de_4_options_refuse():
    q = dict(VALIDE, options=["TCP", "UDP", "ICMP"])
    assert parse_qcm(json.dumps([q])) == []


def test_options_en_double_refusees():
    q = dict(VALIDE, options=["TCP", "tcp", "ICMP", "ARP"])
    assert parse_qcm(json.dumps([q])) == []


def test_index_invalide_refuse():
    for index in (4, -1, "0", True):
        q = dict(VALIDE, answer_index=index)
        assert parse_qcm(json.dumps([q])) == []


def test_melange_garde_la_bonne_reponse():
    client = FakeClient(json.dumps([VALIDE]))
    q = generate_qcm("Un cours", n=1, client=client, rng=random.Random(1))[0]
    assert sorted(q["options"]) == sorted(VALIDE["options"])
    assert q["options"][q["answer_index"]] == "TCP"