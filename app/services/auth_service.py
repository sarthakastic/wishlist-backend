from sqlalchemy.orm import Session

from app.models import User


# Find the user by Google ID, or create them on first login
def get_or_create_google_user(user_data: dict, db: Session) -> User:
    user = db.query(User).filter(
        User.google_id == user_data["google_id"]
    ).first()

    if user:
        return user

    user = User(
        google_id=user_data["google_id"],
        name=user_data["name"],
        # Contributor lookups lowercase emails, so store them lowercased too
        email=user_data["email"].lower(),
        profile_picture=user_data["picture"]
    )

    db.add(user)
    db.commit()
    db.refresh(user)

    return user


def get_user_by_email(email: str, db: Session) -> User | None:
    return db.query(User).filter(User.email == email).first()
