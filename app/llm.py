"""Optional LLM layer. Filled in later; with no key every function is a no-op."""


def get_client():
    return None


def refine_article(client, db, article, companies, rule_mentions):
    return rule_mentions


def classify_message(message, companies, last_tickers):
    return None


def provider_name():
    return "none"
