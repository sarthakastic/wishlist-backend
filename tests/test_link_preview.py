"""Name and price from a pasted product link. No test touches the network."""
import gzip
import json
import socket

import httpx
import pytest

from app.integrations import web_page
from app.integrations.web_page import PageUnavailable, fetch_page
from app.services import link_preview_service as service

PUBLIC_IP = "93.184.216.34"
LINK = "https://shop.example/espresso-machine/p/1"


def product(**extra):
    return {"@context": "https://schema.org", "@type": "Product", "name": "Espresso Machine", **extra}


def offer(price="24999", currency="INR", **extra):
    return {"@type": "Offer", "price": price, "priceCurrency": currency, **extra}


def page(*blocks, head=""):
    scripts = "".join(
        f'<script type="application/ld+json">{b if isinstance(b, str) else json.dumps(b)}</script>'
        for b in blocks
    )
    return f"<html><head>{head}{scripts}</head><body>Hi</body></html>"


def reply(body, status=200, content_type="text/html; charset=utf-8", **headers):
    """A reply that streams, as a real one does."""
    raw = body if isinstance(body, bytes) else body.encode()
    return httpx.Response(
        status, stream=httpx.ByteStream(raw), headers={"content-type": content_type, **headers}
    )


@pytest.fixture
def dns(monkeypatch):
    """Host name -> addresses; anything else is public."""
    table = {}

    def lookup(host, port, *_args):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
                for ip in table.get(host, [PUBLIC_IP])]

    monkeypatch.setattr(web_page.socket, "getaddrinfo", lookup)
    return table


@pytest.fixture
def shop(dns, monkeypatch):
    """Serves pages by host and path, and records each request."""
    pages, requests = {}, []

    def handler(request):
        requests.append(request)
        answer = pages.get(request.headers["host"] + request.url.path, httpx.Response(404))
        if isinstance(answer, str):
            return reply(answer)
        return answer

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(service, "fetch_page", lambda link: fetch_page(link, transport))
    pages["requests"] = requests
    return pages


def read(shop, html, link=LINK):
    shop[link.removeprefix("https://")] = html
    result = service.preview(link)
    return result["name"], result["amount"] and str(result["amount"])


# --- Reading pages ---

@pytest.mark.parametrize("data", [
    product(offers=offer()),
    product(offers=[offer("24,999.00"), offer(24999)]),
    [{"@type": "BreadcrumbList"}, product(offers=offer())],
    {"@graph": [{"@type": "WebPage"}, product(offers=offer())]},
    {"@type": "ItemPage", "mainEntity": product(offers=offer())},
    product(offers={"@type": "AggregateOffer", "lowPrice": 24999, "highPrice": "24999", "priceCurrency": "INR"}),
    product(offers={"@type": "Offer", "priceSpecification": {"price": 24999, "priceCurrency": "INR"}}),
    {**product(), "@type": "ProductGroup", "hasVariant": [product(offers=offer()), product(offers=offer())]},
    {**product(offers=offer()), "@type": ["Product", "Thing"]},
])
def test_reads_product_data(shop, data):
    assert read(shop, page(data)) == ("Espresso Machine", "24999.00")


@pytest.mark.parametrize("offers", [
    offer(currency="USD"),
    {"@type": "Offer", "price": "24999"},
    offer("0"),
    offer("-5"),
    offer("call us"),
    offer("99999999999"),
    offer("NaN"),
    [offer("100"), offer("200")],
    {"@type": "AggregateOffer", "lowPrice": 100, "highPrice": 200, "priceCurrency": "INR"},
    "nonsense", None
])
def test_unclear_price_stays_blank(shop, offers):
    assert read(shop, page(product(offers=offers))) == ("Espresso Machine", None)


def order_form(*prices, currency="INR"):
    return "".join(
        f'<input type="hidden" name="items[0.base][customerVisiblePrice][amount]" value="{price}">'
        f'<input type="hidden" name="items[0.base][customerVisiblePrice][currencyCode]" value="{currency}">'
        for price in prices
    )


@pytest.mark.parametrize("form, amount", [
    (order_form("2490.0"), "2490.00"),
    (order_form("2490.0", "2490.0"), "2490.00"),
    (order_form("2490.0", "1990.0"), None),
    (order_form("24.90", currency="USD"), None),
    ('<input type="hidden" id="attach-base-product-price" value="0.0">', None),
])
def test_amazon_order_form_price(shop, form, amount):
    html = page(head="<title>Espresso Machine : Shop.example: Kitchen</title>") + form
    assert read(shop, html) == ("Espresso Machine", amount)


def test_listing_of_products_gives_no_price(shop):
    other = {**product(offers=offer("10")), "name": "Mug"}
    name, amount = read(shop, page(product(offers=offer()), other, head="<title>Espresso Sale</title>"))
    assert (name, amount) == ("Espresso Sale", None)


def test_related_products_are_ignored(shop):
    data = product(offers=offer(), isRelatedTo={**product(offers=offer("10")), "name": "Mug"})
    assert read(shop, page(data)) == ("Espresso Machine", "24999.00")


def test_broken_data_falls_back_to_meta(shop):
    head = (
        '<meta property="og:title" content="Espresso &amp; Milk Machine | Shop">'
        '<meta property="product:price:amount" content="1,499.50">'
        '<meta property="product:price:currency" content="INR">'
    )
    assert read(shop, page("{oops", "[" * 200_000, head=head)) == ("Espresso & Milk Machine", "1499.50")


@pytest.mark.parametrize("title, name", [
    ("Buy Espresso Machine Online at Best Price in India", "Espresso Machine"),
    ("Espresso Machine : Shop.example: Kitchen", "Espresso Machine"),
    ("Shop.example: Espresso Machine", "Espresso Machine"),
    ("Espresso Machine - 2 Cup - Steel", "Espresso Machine - 2 Cup - Steel"),
    # Block pages and listings: the name comes from the link instead
    ("Access Denied", "Espresso Machine"),
    ("Products - Discover Shop", "Espresso Machine"),
])
def test_cleans_page_titles(shop, title, name):
    assert read(shop, page(head=f"<title>{title}</title>")) == (name, None)


def test_long_names_fit_the_database(shop):
    name, _ = read(shop, page({**product(), "name": "a" * 5000}))
    assert len(name) == 255


@pytest.mark.parametrize("link, name", [
    ("https://x.in/apple-iphone-15-black-128-gb/p/itm6ac6485515ae4", "Apple iPhone 15 Black 128 GB"),
    ("https://x.in/tshirts/roadster/roadster-men-black-tshirt/1700944/buy", "Roadster Men Black Tshirt"),
    ("https://x.in/p/billy-bookcase-white-00263850/", "Billy Bookcase White"),
    ("https://x.in/products/tea_set.html?utm=1", "Tea Set"),
    ("https://x.in/dp/B0CHX1W1XY", None),
    ("https://x.in/", None),
])
def test_name_from_link(link, name):
    assert service.name_from_link(link) == name


# --- Fetching safely ---

@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.5", "172.16.0.1", "192.168.1.1", "169.254.169.254",
    "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255"
])
def test_private_addresses_are_never_contacted(shop, dns, address):
    dns["shop.example"] = [PUBLIC_IP, address]
    assert read(shop, page(product(offers=offer()))) == ("Espresso Machine", None)
    assert shop["requests"] == []


@pytest.mark.parametrize("link", [
    "https://127.0.0.1/a", "https://2130706433/a", "https://[::1]/a", "https://shop.example:8443/a",
    "http://shop.example:8000/a", "https://user:pw@shop.example/a", "ftp://shop.example/a", "file:///etc/passwd"
])
def test_unsafe_links_are_refused(link, monkeypatch):
    def handler(_request):
        raise AssertionError("must not connect")

    with pytest.raises(PageUnavailable):
        fetch_page(link, httpx.MockTransport(handler))


def test_redirect_to_a_private_address_is_refused(shop, dns):
    dns["inside.example"] = ["10.0.0.5"]
    shop["shop.example/s"] = httpx.Response(302, headers={"location": "https://inside.example/secret"})
    shop["inside.example/secret"] = page(product(offers=offer()))
    assert service.preview("https://shop.example/s")["source"] is None
    assert len(shop["requests"]) == 1


def test_connects_to_the_checked_address_with_the_real_host(shop):
    read(shop, page(product()))
    request = shop["requests"][0]
    assert request.url.host == PUBLIC_IP
    assert request.headers["host"] == "shop.example"
    assert request.extensions["sni_hostname"] == "shop.example"


def test_short_links_are_followed_without_cookies(shop):
    shop["sho.rt/x"] = httpx.Response(
        301, headers={"location": "http://shop.example/espresso-machine/p/1", "set-cookie": "a=b"}
    )
    shop["shop.example/espresso-machine/p/1"] = page(product(offers=offer()))
    result = service.preview("https://sho.rt/x")
    assert (result["name"], result["shop"]) == ("Espresso Machine", "shop.example")
    assert "cookie" not in shop["requests"][1].headers
    assert shop["requests"][1].url.scheme == "https"


def test_endless_redirects_stop(shop):
    shop["shop.example/loop"] = httpx.Response(302, headers={"location": "/loop"})
    service.preview("https://shop.example/loop")
    assert len(shop["requests"]) == web_page.MAX_REDIRECTS + 1


def test_zip_bomb_is_cut_off(dns):
    bomb = gzip.compress(b"a" * (web_page.MAX_BYTES * 10))
    transport = httpx.MockTransport(lambda _r: reply(bomb, **{"content-encoding": "gzip"}))
    assert len(fetch_page(LINK, transport).html) == web_page.MAX_BYTES


@pytest.mark.parametrize("response", [
    reply("{}", content_type="application/json"),
    reply("<title>Nope</title>", status=403),
])
def test_blocked_or_not_a_page_uses_the_link(shop, response):
    shop["shop.example/espresso-machine/p/1"] = response
    result = service.preview(LINK)
    assert result == {"name": "Espresso Machine", "amount": None, "shop": "shop.example", "source": "link"}


# --- The endpoint ---

def test_endpoint(client, shop, make_user):
    shop["shop.example/espresso-machine/p/1"] = page(product(offers=offer()))
    assert client.post("/link-preview", json={"url": LINK}).status_code == 401
    assert shop["requests"] == []

    _, headers = make_user("asha@wisho.test")
    res = client.post("/link-preview", json={"url": LINK}, headers=headers)
    assert res.json() == {
        "name": "Espresso Machine", "amount": "24999.00", "shop": "shop.example", "source": "page"
    }
    assert client.post("/link-preview", json={"url": "nope"}, headers=headers).status_code == 422


def test_endpoint_is_rate_limited(client, shop, make_user):
    _, headers = make_user("asha@wisho.test")
    codes = [client.post("/link-preview", json={"url": LINK}, headers=headers).status_code for _ in range(31)]
    assert codes == [200] * 30 + [429]
