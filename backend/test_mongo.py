"""Optional connection check for a configured demo ledger."""
import os

from dotenv import load_dotenv


def main():
    load_dotenv()
    uri = os.getenv("MONGO_URI", "").strip()
    if not uri:
        print("Local simulator selected. MongoDB check skipped.")
        return

    import certifi
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    try:
        with MongoClient(host=uri, serverSelectionTimeoutMS=4000,
                         tlsCAFile=certifi.where()) as client:
            client.admin.command("ping")
    except (ValueError, PyMongoError):
        raise SystemExit("MongoDB connection failed. Check the demo ledger configuration.") from None
    print("MongoDB connection successful.")


if __name__ == "__main__":
    main()
