from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.domain import NormalizedJob
from app.sources.base import SourceAdapter


def as_object(value: dict | list) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Expected an object response from the public job feed")
    return value


class ArbeitnowSource(SourceAdapter):
    name = "Arbeitnow"
    def fetch(self) -> list[NormalizedJob]:
        payload = as_object(self.get_json("https://www.arbeitnow.com/api/job-board-api"))
        return [NormalizedJob(external_id=str(x.get("slug")), source=self.name, direct_url=x.get("url", ""), application_url=x.get("url", ""), company=x.get("company_name", "Unknown"), title=x.get("title", "Untitled"), description=x.get("description", ""), location=x.get("location", ""), country="Germany" if "germany" in x.get("location", "").lower() else "", workplace="remote" if x.get("remote") else "on-site", technologies=x.get("tags", []), published_at=datetime.fromtimestamp(x["created_at"], UTC).isoformat() if x.get("created_at") else None).normalized() for x in payload.get("data", [])]


class GreenhouseSource(SourceAdapter):
    name = "Greenhouse"
    def __init__(self, board: str, **kwargs): super().__init__(**kwargs); self.board = board
    def fetch(self) -> list[NormalizedJob]:
        data = as_object(self.get_json(f"https://boards-api.greenhouse.io/v1/boards/{self.board}/jobs?content=true"))
        return [NormalizedJob(external_id=str(x["id"]), source=f"{self.name}:{self.board}", direct_url=x["absolute_url"], application_url=x["absolute_url"], company=self.board.replace("-", " ").title(), title=x["title"], description=x.get("content", ""), location=x.get("location", {}).get("name", ""), published_at=x.get("updated_at")).normalized() for x in data.get("jobs", [])]


class AshbySource(SourceAdapter):
    name = "Ashby"
    def __init__(self, board: str, **kwargs): super().__init__(**kwargs); self.board = board
    def fetch(self) -> list[NormalizedJob]:
        data = as_object(self.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{self.board}"))
        return [NormalizedJob(external_id=x.get("id", x["jobUrl"]), source=f"{self.name}:{self.board}", direct_url=x["jobUrl"], application_url=x.get("applyUrl", x["jobUrl"]), company=self.board.replace("-", " ").title(), title=x["title"], description=x.get("descriptionHtml", x.get("descriptionPlain", "")), location=x.get("location", ""), workplace="remote" if x.get("isRemote") else "unknown", published_at=x.get("publishedAt")).normalized() for x in data.get("jobs", []) if x.get("isListed", True)]


class SampleSource(SourceAdapter):
    name = "Sample"
    def fetch(self) -> list[NormalizedJob]:
        stamp = datetime.now(UTC) - timedelta(days=2)
        items = [
            ("sample-1", "Northstar Games", "Junior Gameplay Programmer", "Build gameplay systems with Godot, C# and Git. Graduate applicants welcome.", "Stockholm, Sweden", "Sweden", "hybrid"),
            ("sample-2", "Fjord Software", "Graduate Full-Stack Developer", "Join our Angular, Java, Spring Boot and PostgreSQL team. 1 year experience preferred.", "Gothenburg, Sweden", "Sweden", "hybrid"),
            ("sample-3", "Atlas Systems", "Principal Software Architect", "Lead enterprise architecture. 10+ years required. Security clearance required.", "Washington, USA", "United States", "on-site"),
            ("sample-4", "Cloudberry", "React Native Developer", "Develop mobile features using React Native, TypeScript and Firebase. Remote within Sweden.", "Sweden", "Sweden", "remote"),
            ("sample-5", "Baltic Labs", "Backend Engineering Intern", "Work with Python, REST APIs, SQL and Git. Internship with mentorship.", "Remote - Europe", "Sweden", "remote"),
        ]
        return [NormalizedJob(external_id=i, source=self.name, direct_url=f"https://example.com/jobs/{i}", application_url=f"https://example.com/jobs/{i}/apply", company=c, title=t, description=d, location=l, country=country, workplace=w, published_at=stamp.isoformat()).normalized() for i,c,t,d,l,country,w in items]
