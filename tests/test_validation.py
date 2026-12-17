from services.validation import clean_text


def test_limite_de_longueur():
    assert len(clean_text("a" * 500, 100)) == 100


def test_caracteres_de_controle_supprimes():
    assert clean_text("bon\x00jour\x07", 50) == "bonjour"


def test_sauts_de_ligne_conserves():
    assert clean_text("ligne 1\nligne 2", 50) == "ligne 1\nligne 2"


def test_accents_conserves():
    assert clean_text("  réseau élevé  ", 50) == "réseau élevé"