"""For whoever forgot the password: python -m app.reset_login [--tokens]

Removes the account and its sessions, and shows a new setup code. Works while the backend runs.
"""

import argparse
import sys

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import load_settings
from app.infrastructure.database import make_engine
from app.services.login import Login


def main() -> None:
    parser = argparse.ArgumentParser(description="Make a new account possible.")
    parser.add_argument("--tokens", action="store_true", help="remove all API tokens as well")
    arguments = parser.parse_args()
    engine = make_engine(load_settings())
    try:
        code = Login(engine).reset(tokens=arguments.tokens)
    except SQLAlchemyError as error:
        raise SystemExit(f"The database cannot be used: {type(error).__name__}") from None
    finally:
        engine.dispose()
    sys.stdout.write(
        "The account is removed, and everybody is logged out within 10 seconds.\n"
        "Open the dashboard and make a new one with this setup code:\n\n"
        f"  {code}\n"
    )


if __name__ == "__main__":
    main()
