"""Only installed by tests with an isolated reader or loopback TLS adapter."""
from urllib.parse import quote_plus
import json


def search(session,query):
    url = 'https://search.test/json/?q='+quote_plus(query)
    session.permit(url)
    return session.parse_results(json.loads(session.request(url)))
