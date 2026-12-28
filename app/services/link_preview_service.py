"""Name and price for a product link, read from the shop's own page (no AI).

A blank is better than a wrong value: the price is only returned when the page states
one rupee price for one product.
"""
import html
import json
import logging
import re
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from app.integrations.web_page import Page, PageUnavailable, fetch_page

logger = logging.getLogger(__name__)

NAME_MAX = 255
AMOUNT_MAX = Decimal("9999999999.99")  # items.amount is Numeric(12, 2)

# Titles of block and error pages, which are not product names
NOT_A_PRODUCT = re.compile(
    r"\b(?:access denied|page not found|not found|just a moment|robot check|captcha|"
    r"are you a human|attention required|forbidden|error|sign in|log ?in|unavailable)\b",
    re.IGNORECASE
)
# How words from a link are written when they aren't simply capitalised
WORD_CASE = {
    "gb": "GB", "tb": "TB", "mb": "MB", "tv": "TV", "usb": "USB", "led": "LED",
    "iphone": "iPhone", "ipad": "iPad", "and": "and", "for": "for", "with": "with",
    "of": "of", "in": "in"
}


# Amazon publishes no product data; its order form states the price being charged
AMAZON_PRICE = re.compile(r"items\[[\w.]+\]\[customerVisiblePrice\]\[(amount|currencyCode)\]")


class _PageReader(HTMLParser):
    """Collects <title>, <meta> values, JSON-LD blocks and Amazon's order form price."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta: dict[str, str] = {}
        self.blocks: list[str] = []
        self.order_form: dict[str, set[str]] = {"amount": set(), "currencyCode": set()}
        self._inside: str | None = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "meta":
            key = (values.get("property") or values.get("name") or "").lower()
            if key and values.get("content"):
                self.meta.setdefault(key, values["content"])
        elif tag == "input":
            if field := AMAZON_PRICE.fullmatch(values.get("name") or ""):
                self.order_form[field[1]].add(values.get("value") or "")
        elif tag == "title" and not self.title:
            self._inside = "title"
        elif tag == "script" and "ld+json" in (values.get("type") or "").lower():
            self._inside = "json"
            self.blocks.append("")

    def handle_endtag(self, tag):
        if tag in ("title", "script"):
            self._inside = None

    def handle_data(self, data):
        if self._inside == "title":
            self.title += data
        elif self._inside == "json":
            self.blocks[-1] += data


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]


def _types(node: dict) -> set[str]:
    return {str(t).rsplit("/", 1)[-1] for t in _as_list(node.get("@type"))}


def _products(data) -> list[dict]:
    """The products a page is about; not related items or category listings."""
    found = []
    for node in _as_list(data):
        if not isinstance(node, dict):
            continue
        if _types(node) & {"Product", "ProductGroup", "IndividualProduct"}:
            found.append(node)
        else:
            for key in ("@graph", "mainEntity"):
                if key in node:
                    found += _products(node[key])
    return found


def _amount(value) -> Decimal | None:
    text = re.sub(r"[₹,\s]", "", str(value))
    if not re.fullmatch(r"\d{1,10}(\.\d+)?", text, re.ASCII):
        return None
    try:
        amount = Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    return amount if 0 < amount <= AMOUNT_MAX else None


def _offer_prices(product: dict) -> set[Decimal | None]:
    """Every rupee price on offer; None stands for one we can't pin down."""
    prices: set[Decimal | None] = set()
    for offer in _as_list(product.get("offers")):
        if not isinstance(offer, dict):
            continue
        specs = [s for s in _as_list(offer.get("priceSpecification")) if isinstance(s, dict)]
        spec = specs[0] if len(specs) == 1 else {}
        currency = offer.get("priceCurrency") or spec.get("priceCurrency")
        if str(currency).upper() != "INR":
            continue
        if "price" in offer or "price" in spec:
            prices.add(_amount(offer.get("price", spec.get("price"))))
        elif "lowPrice" in offer:
            low = _amount(offer["lowPrice"])
            # A price range means the shop needs a size or colour first
            prices.add(low if low == _amount(offer.get("highPrice", offer["lowPrice"])) else None)
        else:
            prices |= _offer_prices(offer)
    for variant in _as_list(product.get("hasVariant")):
        if isinstance(variant, dict):
            prices |= _offer_prices(variant)
    return prices


def _clean(value) -> str | None:
    if not isinstance(value, str):
        return None
    # Some shops escape names twice
    text = " ".join(html.unescape(value).replace("\x00", "").split())
    return text[:NAME_MAX].strip() or None


def _shop(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _brand(url: str) -> str:
    """The shop's own word in its address: www.amazon.in -> amazon"""
    parts = _shop(url).split(".")
    if len(parts) > 2 and parts[-2] in ("co", "com", "net", "org"):
        parts = parts[:-1]
    return parts[-2] if len(parts) > 1 else parts[0]


def _clean_title(value, url: str) -> str | None:
    """A page title without the shop's name and sales wording around the product."""
    title = _clean(value)
    if not title:
        return None

    def names_shop(text: str) -> bool:
        return _brand(url) in re.sub(r"[^a-z0-9]", "", text.lower())

    separators = list(re.finditer(r"\s*[|:–—]\s+|\s+[|:–—]|\s+-\s+", title))
    if separators and names_shop(title[:separators[0].start()]):
        title = title[separators[0].end():]
        separators = list(re.finditer(r"\s*[|:–—]\s+|\s+[|:–—]|\s+-\s+", title))
    for index, separator in enumerate(separators):
        end = separators[index + 1].start() if index + 1 < len(separators) else len(title)
        if names_shop(title[separator.end():end]):
            title = title[:separator.start()]
            break

    sales = re.fullmatch(r"buy (.+?)(?: online| at (?:the )?best| at low).*", title, re.IGNORECASE)
    title = (sales.group(1) if sales else title).strip()

    if not title or NOT_A_PRODUCT.search(title) or title.lower() in (_brand(url), _shop(url)):
        return None
    return title


def _is_home(url: str) -> bool:
    return urlsplit(url).path in ("", "/")


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]{2,}", text.lower()))


def read_product(page: Page, link: str) -> tuple[str | None, Decimal | None]:
    reader = _PageReader()
    reader.feed(page.html)

    products = []
    for block in reader.blocks:
        try:
            products += _products(json.loads(block, strict=False))
        except (ValueError, RecursionError):
            continue

    names = {name.lower(): name for p in products if (name := _clean(p.get("name")))}
    name = amount = None

    # Several different products: a listing, so none of them is "the" product
    if len(names) <= 1:
        name = next(iter(names.values()), None)
        prices = set().union(*(_offer_prices(p) for p in products))
        if len(prices) == 1:
            amount = prices.pop()
        elif not prices:
            for prefix in ("product:price", "og:price"):
                if reader.meta.get(f"{prefix}:currency", "").strip().upper() == "INR":
                    amount = _amount(reader.meta.get(f"{prefix}:amount", ""))
                    break

        # Sellers or sizes with different prices leave more than one amount: no answer
        form = reader.order_form
        if not prices and amount is None and form["currencyCode"] == {"INR"}:
            amounts = {_amount(value) for value in form["amount"]}
            amount = amounts.pop() if len(amounts) == 1 else None

    if not name and not _is_home(page.url):
        expected = name_from_link(link)
        for title in (reader.meta.get("og:title"), reader.title):
            name = _clean_title(title, page.url)
            # Shops send removed products to a listing page: its title shares no
            # words with the product named in the link
            if name and expected and not _words(name) & _words(expected):
                name = None
            if name:
                break
    return name, amount


def name_from_link(url: str) -> str | None:
    """apple-iphone-15-black-128-gb -> Apple iPhone 15 Black 128 GB"""
    for segment in reversed(urlsplit(url).path.split("/")):
        segment = re.sub(r"\.(html?|php|aspx?)$", "", unquote(segment), flags=re.IGNORECASE)
        words = [w for w in re.split(r"[-_+\s]+", segment) if w]
        # Product codes at the end aren't part of the name
        while words and re.fullmatch(r"p|dp|(?=.*\d)[A-Za-z0-9]{7,}", words[-1]):
            words.pop()
        if len(words) < 2 or sum(bool(re.search(r"[^\W\d]", w)) for w in words) < 2:
            continue
        name = " ".join(
            WORD_CASE.get(w.lower(), w if any(c.isupper() for c in w) else w.capitalize())
            for w in words
        )
        name = _clean(name[:1].upper() + name[1:] if name[:6] != "iPhone" else name)
        if name and not NOT_A_PRODUCT.search(name):
            return name
    return None


def preview(link: str) -> dict:
    name = amount = None
    reached = link
    try:
        page = fetch_page(link)
        reached = page.url
        name, amount = read_product(page, link)
    except PageUnavailable as error:
        reached = error.url or link
        # The shop only: links can carry personal tracking details
        logger.info("link preview unavailable for %s: %s", _shop(link), error)

    source = "page" if name or amount else None
    if not name:
        name = name_from_link(link) or name_from_link(reached)
        source = source or ("link" if name else None)

    return {"name": name, "amount": amount, "shop": _shop(reached), "source": source}
