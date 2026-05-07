import time
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def run_ingestion():
    """
    Mock ingestion worker that fetches OHLCV and stores it.
    Real implementation will poll broker/exchange APIs.
    """
    logger.info("Starting ingestion worker...")
    while True:
        # 1. Fetch raw data
        # 2. Store to ohlcv_raw
        # 3. Call DataCleaner
        # 4. Store to ohlcv_clean
        logger.info("Ingestion worker heartbeat. Polling data...")
        time.sleep(60)

if __name__ == "__main__":
    run_ingestion()
