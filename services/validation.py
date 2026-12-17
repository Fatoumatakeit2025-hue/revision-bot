MAX_TITLE = 100
MAX_COURSE_CHARS = 20000
MAX_QUESTION_CHARS = 500
MAX_ANSWER_CHARS = 2000


def clean_text(text, max_len):
    """Supprime les caractères de contrôle et limite la longueur."""
    text = "".join(ch for ch in text if ch in "\n\t" or ch.isprintable())
    return text.strip()[:max_len]