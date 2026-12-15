import sys

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    GROQ_API_KEY: str = ""
    GEMINI_API_KEY: str = ""  # optional: only used for questions that contain images

    APP_URL: str = "http://localhost:8000"

    # Old settings (JWT_SECRET, ENCRYPTION_KEY, GOOGLE_*, DATABASE_URL) may still be in an
    # existing .env file or in Render's environment. Ignore them instead of failing at startup.
    model_config = {"env_file": ".env", "case_sensitive": True, "extra": "ignore"}

    def validate_production(self) -> None:
        """Fail fast if a required key is missing."""
        errors = []
        if not self.GROQ_API_KEY:
            errors.append("GROQ_API_KEY is required")
        if errors:
            print("STARTUP ERROR — missing configuration:")
            for e in errors:
                print(f"  • {e}")
            sys.exit(1)
        if not self.GEMINI_API_KEY:
            print("Note: GEMINI_API_KEY is not set, so questions with images cannot be answered.")


settings = Settings()