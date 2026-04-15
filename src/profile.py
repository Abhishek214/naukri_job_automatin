import os
from pathlib import Path

import yaml


def load_profile(path: str = "config/profile.yaml") -> dict:
    profile_path = Path(path)
    if not profile_path.exists():
        example_path = Path("config/profile.example.yaml")
        if example_path.exists():
            return _load_yaml(example_path)
        return {}

    return _load_yaml(profile_path)


def _load_yaml(path: Path) -> dict:
    try:
        with open(path) as f:
            data = yaml.safe_load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_credentials(profile: dict) -> tuple[str, str]:
    email = os.environ.get("NAUKRI_EMAIL") or profile.get("naukri_credentials", {}).get("email", "")
    password = os.environ.get("NAUKRI_PASSWORD") or profile.get("naukri_credentials", {}).get("password", "")
    return email, password
