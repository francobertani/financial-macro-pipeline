"""
Fetches the official USD/ARS exchange rate from the BCRA public API
(estadisticascambiarias endpoint) and saves it as CSV to data/raw/bcra/.

BCRA API: https://api.bcra.gob.ar/estadisticascambiarias/v1.0/Cotizaciones?fecha=YYYY-MM-DD
The endpoint returns all currencies for a given date; this script extracts USD (tipoCotizacion).
Non-business days (weekends, holidays) are skipped automatically when the API returns no data.
"""

import csv
import logging
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("bcra.fetch_exchange_rate")

BASE_URL = "https://api.bcra.gob.ar/estadisticascambiarias/v1.0/Cotizaciones"
CURRENCY_CODE = "USD"
OUTPUT_DIR = Path(os.getenv("BCRA_OUTPUT_DIR", "data/raw/bcra"))
REQUEST_TIMEOUT = int(os.getenv("BCRA_REQUEST_TIMEOUT", "30"))
REQUEST_DELAY = float(os.getenv("BCRA_REQUEST_DELAY", "0.3"))  # seconds between calls

_today = date.today()
DEFAULT_DESDE = (_today - timedelta(days=365)).isoformat()
DEFAULT_HASTA = _today.isoformat()


def _date_range(desde: str, hasta: str):
    """Yield every date from desde to hasta inclusive."""
    start = date.fromisoformat(desde)
    end = date.fromisoformat(hasta)
    if start > end:
        raise ValueError(f"desde ({desde}) must be <= hasta ({hasta})")
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def fetch_rate_for_date(target_date: date) -> dict | None:
    """
    Return the USD exchange rate record for target_date, or None if the
    API has no data (weekend / holiday / future date).
    Raises on network or unexpected HTTP errors.
    """
    params = {"fecha": target_date.isoformat()}

    try:
        response = requests.get(BASE_URL, params=params, timeout=REQUEST_TIMEOUT)
    except requests.exceptions.Timeout:
        logger.error("Request timed out for %s", target_date)
        raise
    except requests.exceptions.RequestException as exc:
        logger.error("Network error for %s: %s", target_date, exc)
        raise

    if response.status_code == 404:
        logger.debug("No data for %s (non-business day or out of range)", target_date)
        return None

    if response.status_code != 200:
        logger.warning(
            "Unexpected status %d for %s — skipping. Body: %s",
            response.status_code,
            target_date,
            response.text[:200],
        )
        return None

    payload = response.json()
    results = payload.get("results", {})
    detalle = results.get("detalle", [])

    usd = next((row for row in detalle if row.get("codigoMoneda") == CURRENCY_CODE), None)
    if usd is None:
        logger.warning("USD entry not found in response for %s", target_date)
        return None

    return {
        "fecha": results.get("fecha", target_date.isoformat()),
        "codigo_moneda": usd["codigoMoneda"],
        "descripcion": usd["descripcion"],
        "tipo_pase": usd.get("tipoPase"),
        "tipo_cotizacion": usd.get("tipoCotizacion"),
    }


def fetch_exchange_rates(desde: str = DEFAULT_DESDE, hasta: str = DEFAULT_HASTA) -> list[dict]:
    """Collect daily USD/ARS rates for every date in [desde, hasta]."""
    records = []
    dates = list(_date_range(desde, hasta))
    logger.info("Fetching USD rate for %d dates (%s → %s)", len(dates), desde, hasta)

    for i, d in enumerate(dates, 1):
        record = fetch_rate_for_date(d)
        if record:
            records.append(record)
        if i < len(dates):
            time.sleep(REQUEST_DELAY)

    logger.info("Collected %d records (skipped %d non-business days)", len(records), len(dates) - len(records))
    return records


def save_to_csv(records: list[dict], output_dir: Path, hasta: str) -> Path:
    """Write records to a dated CSV file and return the path."""
    output_dir.mkdir(parents=True, exist_ok=True)

    filename = f"exchange_rate_usd_{hasta}.csv"
    filepath = output_dir / filename

    if not records:
        logger.warning("No records to save — skipping CSV write.")
        return filepath

    fieldnames = ["fecha", "codigo_moneda", "descripcion", "tipo_pase", "tipo_cotizacion"]

    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)

    logger.info("Saved %d rows → %s", len(records), filepath.resolve())
    return filepath


def main() -> None:
    desde = os.getenv("BCRA_DESDE", DEFAULT_DESDE)
    hasta = os.getenv("BCRA_HASTA", DEFAULT_HASTA)

    try:
        records = fetch_exchange_rates(desde=desde, hasta=hasta)
        save_to_csv(records, OUTPUT_DIR, hasta)
    except Exception:
        logger.exception("Ingestion failed — see traceback above.")
        sys.exit(1)


if __name__ == "__main__":
    main()
