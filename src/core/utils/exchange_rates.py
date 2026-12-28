"""Среднемесячные курсы к рублю из ежедневных котировок Банка России."""

import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from statistics import mean
from uuid import uuid4
from xml.etree import ElementTree

import requests

from src.config.paths import CACHE_DIR


logger = logging.getLogger(__name__)
SOURCE = 'https://www.cbr.ru/scripts/XML_dynamic.asp'
CODES = {
    'USD': 'R01235', 'EUR': 'R01239', 'KZT': 'R01335', 'BYN': 'R01090B', 'BYR': 'R01090',
    'UAH': 'R01720', 'UZS': 'R01717', 'KGS': 'R01370', 'AZN': 'R01020A', 'GEL': 'R01210',
}
FIRST = date(2002, 1, 1)
CACHE = CACHE_DIR / 'exchange_rates' / 'monthly_cbr.json'


def _parse(raw, code):
    if len(raw) > 8_000_000 or b'<!' in raw:
        raise ValueError('Недопустимый ответ справочника курсов')
    root = ElementTree.fromstring(raw.decode('cp1251'))
    if root.tag != 'ValCurs' or root.get('ID') != code:
        raise ValueError('Банк России не подтвердил код валюты')
    months = defaultdict(dict)
    for row in root.findall('Record'):
        day = datetime.strptime(row.attrib['Date'], '%d.%m.%Y').date()
        rate = Decimal(row.findtext('Value').replace(',', '.')) / Decimal(row.findtext('Nominal'))
        if not rate.is_finite() or rate <= 0:
            raise ValueError('Некорректная котировка')
        months[day.isoformat()[:7]][day] = rate
    return {month: float(mean(values.values())) for month, values in months.items()}


def _download(code, start, end):
    params = {'date_req1': start.strftime('%d/%m/%Y'), 'date_req2': end.strftime('%d/%m/%Y'), 'VAL_NM_RQ': code}
    response = requests.get(SOURCE, params=params, timeout=(5, 25))
    response.raise_for_status()
    return _parse(response.content, code)


@lru_cache(maxsize=2)
def _load(path, stamp):
    return json.loads(path.read_text(encoding='utf-8'))


def monthly_rates():
    try:
        return _load(CACHE, CACHE.stat().st_mtime_ns)
    except FileNotFoundError:
        return {}


def currency_code(code):
    value = str(code or '').strip().upper()
    return 'RUB' if value in ('РУБ', 'RUR') else value


def conversion_factor(month, source, target='RUB', *, rates=None):
    """Множитель для одной единицы. Пробел в ряду не заполняется современным курсом."""
    source, target = currency_code(source), currency_code(target)
    if not source or not target:
        return None
    if source == target:
        return 1.0
    data = monthly_rates() if rates is None else rates
    src = 1 if source == 'RUB' else data.get(source, {}).get(month)
    dst = 1 if target == 'RUB' else data.get(target, {}).get(month)
    return src / dst if src and dst else None


def refresh_monthly_rates(*, force=False):
    now = datetime.now(timezone.utc)
    if not force and CACHE.exists() and datetime.fromtimestamp(CACHE.stat().st_mtime, timezone.utc).date() == now.date():
        return {}
    previous = monthly_rates()
    data = {key: dict(values) for key, values in previous.items()}
    for currency, code in CODES.items():
        existing = data.setdefault(currency, {})
        start = FIRST
        if not force and existing:
            start = datetime.strptime(max(existing), '%Y-%m').date()
            start = (start - timedelta(days=1)).replace(day=1)
        try:
            values = _download(code, start, now.date())
            if values:
                existing.update(values)
        except (requests.RequestException, ValueError, ArithmeticError, ElementTree.ParseError,
                TypeError, AttributeError, KeyError) as error:
            logger.warning('Не удалось обновить курс %s (%s)', currency, type(error).__name__)
    if not data.get('USD'):
        raise ValueError('Нет курса доллара США')
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    temporary = CACHE.with_suffix(f'.{uuid4().hex}.tmp')
    try:
        temporary.write_text(json.dumps(data, sort_keys=True), encoding='utf-8')
        temporary.replace(CACHE)
    finally:
        temporary.unlink(missing_ok=True)
    return {key: len(rows) for key, rows in data.items()}
