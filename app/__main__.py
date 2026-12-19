import logging
import os

import uvicorn


def main() -> None:
    level = os.environ.get("LEXICON_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    uvicorn.run(
        "app.main:app",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "1776")),
        # Who may tell Lexicon the real visitor address and whether it was https (X-Forwarded-*): only the
        # proxies listed here. Nobody by default, so a stranger can't claim to be someone else.
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("LEXICON_TRUSTED_PROXIES", "127.0.0.1"),
        log_level=level.lower(),
        access_log=False,
    )


if __name__ == "__main__":
    main()
