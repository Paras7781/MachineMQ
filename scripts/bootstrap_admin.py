"""First-run interactive or CLI-parameterized Administrator bootstrap for MachinaIQ."""
import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select

from app.core.database import Base, get_engine, get_session_factory
from app.core.security import hash_password
from app.models.auth import Role, User, UserRole
from app.services.bootstrap_service import ensure_system_baseline


def main() -> None:
    parser = argparse.ArgumentParser(description="Create initial MachinaIQ Administrator user")
    parser.add_argument("--employee-id", default="EMP-001")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--full-name", default="System Administrator")
    parser.add_argument("--email", default=None)
    parser.add_argument("--password", default=None, help="Omit to prompt interactively")
    args = parser.parse_args()

    password = args.password
    if not password:
        password = getpass.getpass("Enter administrator password (min 8 chars): ")
        confirm = getpass.getpass("Confirm administrator password: ")
        if password != confirm:
            print("Error: passwords do not match.", file=sys.stderr)
            sys.exit(1)

    if len(password) < 8:
        print("Error: password must be at least 8 characters.", file=sys.stderr)
        sys.exit(1)

    Base.metadata.create_all(bind=get_engine())
    with get_session_factory()() as db:
        company = ensure_system_baseline(db)
        existing = db.scalar(select(User).where(User.username == args.username))
        if existing:
            print(f"User '{args.username}' already exists (id={existing.id}).")
            return

        admin_role = db.scalar(select(Role).where(Role.code == "ADMIN"))
        user = User(
            company_id=company.id,
            employee_id=args.employee_id,
            username=args.username,
            full_name=args.full_name,
            email=args.email,
            password_hash=hash_password(password),
            is_active=True,
            must_change_password=False,
        )
        db.add(user)
        db.flush()
        db.add(UserRole(user_id=user.id, role_id=admin_role.id))
        db.commit()
        print(f"Administrator '{args.username}' created successfully (id={user.id}).")


if __name__ == "__main__":
    main()

