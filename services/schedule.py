from datetime import date, timedelta

LABELS = {
    "cards": "Fiches de révision",
    "qcm": "QCM d'entraînement",
    "mock": "Examen blanc",
    "express": "Révision express",
    "exam": "Jour de l'examen",
}


def activity_for(days_left):
    if days_left == 0:
        return "exam"
    if days_left == 1:
        return "express"
    if days_left == 3:
        return "mock"
    if days_left == 5:
        return "qcm"
    if days_left in (2, 4, 6):
        return "cards"
    return "qcm" if days_left % 3 == 0 else "cards"


def day_by_day(exam_date, hours_per_day, today=None):
    """Un planning par jour, d'aujourd'hui jusqu'au jour de l'examen inclus."""
    today = today or date.today()
    total = (exam_date - today).days
    if total < 0:
        raise ValueError("La date de l'examen est passée.")
    schedule = []
    for offset in range(total + 1):
        days_left = total - offset
        activity = activity_for(days_left)
        schedule.append({
            "date": today + timedelta(days=offset),
            "days_left": days_left,
            "label_j": f"J-{days_left}" if days_left else "Jour J",
            "activity": activity,
            "title": LABELS[activity],
            "minutes": 0 if activity == "exam" else round(hours_per_day * 60),
        })
    return schedule