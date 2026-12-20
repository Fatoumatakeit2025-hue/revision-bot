from db.database import get_connection, get_courses, DB_PATH


def get_owned_course(user_id, course_id, path=DB_PATH):
    """Retourne le cours s'il appartient à l'utilisateur, sinon None."""
    for course in get_courses(user_id, path):
        if course["id"] == course_id:
            return course
    return None


def owns_question(user_id, question_id, path=DB_PATH):
    with get_connection(path) as conn:
        row = conn.execute(
            "SELECT q.id FROM questions q JOIN courses c ON c.id = q.course_id "
            "WHERE q.id = ? AND c.user_id = ?",
            (question_id, user_id),
        ).fetchone()
    return row is not None