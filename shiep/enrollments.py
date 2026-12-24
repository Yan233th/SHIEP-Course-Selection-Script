"""Local evidence of submissions, separate from the plan and public seat counts."""

import tomllib

from shiep.config import ConfigError, write_config


class Enrollments:
    def __init__(self, origin, config_path=None):
        self.path = config_path.resolve().with_suffix(".enrollments.toml") if config_path else None
        self.data = self.read() if self.path else {}
        self.accounts = self.data.setdefault(origin, {})

    def read(self):
        try:
            if self.path.is_symlink():
                raise OSError
            with self.path.open("rb") as source:
                document = tomllib.load(source)
            if document.keys() != {"enrollments"}:
                raise ValueError
            data = document["enrollments"]
            for accounts in data.values():
                for tables in accounts.values():
                    for lessons in tables.values():
                        if any(value not in ("enrolled", "unknown") for value in lessons.values()):
                            raise ValueError
            return data
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, AttributeError, RecursionError) as exc:
            raise ConfigError(f"Cannot read {self.path.name}. Check the enrollment records") from exc

    def save(self):
        if self.path:
            try:
                write_config(self.path, {"enrollments": self.data})
            except (OSError, ValueError, TypeError) as exc:
                raise ConfigError(f"Cannot save {self.path.name}. Check the portal before retrying") from exc

    def table(self, label, profile):
        return self.accounts.get(label, {}).get(profile, {})

    def record(self, label, profile, lesson, outcome):
        lessons = self.accounts.setdefault(label, {}).setdefault(profile, {})
        previous = lessons.get(lesson)
        if previous == outcome:
            return
        if outcome is None:
            del lessons[lesson]
        else:
            lessons[lesson] = outcome
        try:
            self.save()
        except ConfigError:
            # Another account in this run may still save its own results.
            if previous is None:
                del lessons[lesson]
            else:
                lessons[lesson] = previous
            raise

    def copy_account(self, previous, label):
        if previous not in self.accounts:
            return
        # Keep the old key valid even if replacing config.toml subsequently fails.
        tables = self.accounts.setdefault(label, {})
        for profile, records in self.accounts[previous].items():
            lessons = tables.setdefault(profile, {})
            for lesson, outcome in records.items():
                if lessons.get(lesson) != "unknown":
                    lessons[lesson] = outcome
        self.save()
