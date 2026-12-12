"""Local, data-backed machine-learning features for expense tracking."""

from datetime import date, timedelta

try:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LinearRegression
    from sklearn.naive_bayes import MultinomialNB
    from sklearn.pipeline import make_pipeline
except (ImportError, OSError) as error:
    SKLEARN_AVAILABLE = False
    _SKLEARN_IMPORT_ERROR = error
else:
    SKLEARN_AVAILABLE = True
    _SKLEARN_IMPORT_ERROR = None

CATEGORIES = (
    "Food",
    "Travel",
    "Shopping",
    "Bills",
    "Education",
    "Healthcare",
    "Others",
)

_EXAMPLES = {
    "Food": (
        "groceries supermarket fresh vegetables produce",
        "restaurant dinner lunch takeaway cafe coffee",
        "bakery breakfast meal delivery food market",
        "snacks drinks weekly grocery shopping",
        "pizza dining out food order",
        "milk bread fruits butcher",
    ),
    "Travel": (
        "bus metro train subway public transport ticket",
        "taxi rideshare uber cab trip",
        "fuel petrol gas station car",
        "flight airfare hotel travel booking",
        "parking toll commute",
        "railway pass travel fare",
    ),
    "Shopping": (
        "clothing shoes fashion store purchase",
        "electronics laptop phone accessories",
        "online shopping household supplies",
        "books gifts retail order",
        "home decor furniture",
        "shopping mall purchase",
    ),
    "Bills": (
        "electricity water gas utility bill",
        "internet broadband phone monthly plan",
        "rent mortgage payment",
        "insurance premium subscription",
        "mobile recharge cable bill",
        "maintenance service charge",
    ),
    "Education": (
        "tuition university school fees",
        "online course learning class",
        "textbooks stationery study materials",
        "exam registration training workshop",
        "education certification software course",
        "school supplies education",
    ),
    "Healthcare": (
        "doctor hospital clinic appointment",
        "pharmacy medicine prescription",
        "health insurance medical test",
        "dentist checkup treatment",
        "therapy healthcare consultation",
        "vitamins medical supplies",
    ),
    "Others": (
        "salary paycheck wages income",
        "bank transfer savings deposit",
        "gift donation charity",
        "miscellaneous expense service",
        "cash withdrawal personal expense",
        "other uncategorized payment",
    ),
}

_TRAINING_TEXTS = [
    text for category in CATEGORIES for text in _EXAMPLES[category]
]
_TRAINING_LABELS = [
    category for category in CATEGORIES for _ in _EXAMPLES[category]
]
if SKLEARN_AVAILABLE:
    _CATEGORY_MODEL = make_pipeline(
        TfidfVectorizer(ngram_range=(1, 2), strip_accents="unicode"),
        MultinomialNB(alpha=0.15),
    )
    _CATEGORY_MODEL.fit(_TRAINING_TEXTS, _TRAINING_LABELS)
else:
    _CATEGORY_MODEL = None


def _require_sklearn():
    if not SKLEARN_AVAILABLE:
        raise RuntimeError(
            "The scikit-learn models could not load. Install the project requirements "
            "in a Python environment that permits scikit-learn's compiled extensions."
        ) from _SKLEARN_IMPORT_ERROR


def categorise(description, return_confidence=False):
    """Classify a description with the bundled TF-IDF/Naive Bayes model."""
    _require_sklearn()
    probabilities = _CATEGORY_MODEL.predict_proba([description])[0]
    best_index = probabilities.argmax()
    result = str(_CATEGORY_MODEL.classes_[best_index])
    if return_confidence:
        return result, round(float(probabilities[best_index]), 3)
    return result


def _month_sequence(end_month, count):
    year, month = end_month.year, end_month.month
    result = []
    for _ in range(count):
        result.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            year -= 1
            month = 12
    return list(reversed(result))


def _next_month(month):
    next_month = month.replace(day=28)  # Always within the current month.
    return (next_month + timedelta(days=4)).replace(day=1).strftime("%Y-%m")


def forecast_next_month(transactions, today=None):
    """Fit a linear trend to recorded monthly outflow and project one month."""
    _require_sklearn()
    today = today or date.today()
    month_keys = _month_sequence(today.replace(day=1), 6)
    monthly_totals = {month: 0.0 for month in month_keys}
    for transaction in transactions:
        transaction_date = transaction["date"]
        if transaction_date[:7] in monthly_totals:
            monthly_totals[transaction_date[:7]] += float(transaction["amount"])

    observations = [
        {"month": month, "expenses": round(monthly_totals[month], 2)}
        for month in month_keys
    ]
    active_months = sum(item["expenses"] > 0 for item in observations)
    if active_months < 2:
        return {
            "available": False,
            "amount": None,
            "next_month": _next_month(today),
            "model": "Linear regression",
            "months_observed": active_months,
            "explanation": "Record expenses in at least two different months to build a meaningful forecast.",
            "history": observations,
        }

    first_active_month = next(
        index for index, item in enumerate(observations) if item["expenses"] > 0
    )
    x_values = list(range(first_active_month, len(observations)))
    y_values = [observations[index]["expenses"] for index in x_values]
    model = LinearRegression()
    model.fit([[index] for index in x_values], y_values)
    prediction = max(0.0, float(model.predict([[len(month_keys)]])[0]))
    average = sum(y_values) / len(y_values)
    direction = "increasing" if model.coef_[0] > average * 0.05 else (
        "decreasing" if model.coef_[0] < -average * 0.05 else "relatively steady"
    )
    next_month = _next_month(today)
    return {
        "available": True,
        "amount": round(prediction, 2),
        "next_month": next_month,
        "model": "Linear regression",
        "months_observed": active_months,
        "explanation": (
            f"Fit to {len(x_values)} calendar months; expenses were recorded in "
            f"{active_months} of them. "
            f"Your recent spending trend is {direction}; this is an estimate, "
            "not a guarantee."
        ),
        "history": observations,
    }
