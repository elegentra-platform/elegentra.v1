"""The six areas customers can rate in a review (each optional, 1–5)."""

ASPECTS = [
    {
        "key": "cleanliness", "label": "Cleanliness", "short": "Cleanliness",
        "icon": "fa-broom", "color": "#9b5de5",
        "question": "How clean and hygienic was the salon?",
    },
    {
        "key": "staff", "label": "Staff Behaviour", "short": "Staff",
        "icon": "fa-face-smile", "color": "#3b82f6",
        "question": "How friendly and respectful were the staff?",
    },
    {
        "key": "service_quality", "label": "Service Quality", "short": "Service",
        "icon": "fa-award", "color": "#e64980",
        "question": "How happy are you with the result?",
    },
    {
        "key": "value", "label": "Value for Money", "short": "Value",
        "icon": "fa-piggy-bank", "color": "#43a047",
        "question": "Was it worth the price you paid?",
    },
    {
        "key": "ambience", "label": "Ambience", "short": "Ambience",
        "icon": "fa-spa", "color": "#f08c00",
        "question": "How did the place look and feel?",
    },
    {
        "key": "waiting_time", "label": "Waiting Time", "short": "Waiting",
        "icon": "fa-hourglass-half", "color": "#12a594",
        "question": "How short was your wait? (5 = no waiting)",
        "note": "Shorter wait is better",
    },
]

ASPECT_KEYS = [a["key"] for a in ASPECTS]

SCORE_LABELS = {1: "Poor", 2: "Fair", 3: "Good", 4: "Very good", 5: "Excellent"}


def percent(score):
    """A 1–5 score (or average) as a 0–100 percentage."""
    if score is None:
        return None
    return int(round(float(score) * 20))
