from backend.config import load_config
from backend.db import init_database, seed_demo_data


def main():
    cfg = load_config()
    conn = init_database(cfg.db_path)
    seed_demo_data(conn)
    print(f"Database ready and seeded at: {cfg.db_path}")
    print("Demo accounts (password: ProctorPass123!):")
    print("- harika@adityauniversity.in (Information Technology)")
    print("- vikram.nair@adityauniversity.in (Computer Science)")


if __name__ == "__main__":
    main()
