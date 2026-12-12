import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
OUTPUT_PATH = ROOT / "data" / "resources.md"
GITHUB_API = "https://api.github.com/search/repositories"


def load_config(path=CONFIG_PATH):
    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def normalize_url(url):
    """Normalize URLs enough to avoid common duplicate entries."""
    return (url or "").strip().rstrip("/").lower()


def is_allowed_license(license_info, allowed_licenses):
    if not license_info:
        return False
    spdx_id = license_info.get("spdx_id")
    return bool(spdx_id and spdx_id in allowed_licenses)


def curated_resources(config):
    resources = []
    for item in config.get("curated_resources", []):
        resources.append({
            "title": item["title"],
            "url": item["url"],
            "category": item["category"],
            "description": item.get("description", ""),
            "source": item.get("source", "Curadoria manual"),
            "access": item.get("access", "Gratuito para estudar"),
            "license": item.get("license", "Consulte os termos do material"),
            "kind": item.get("kind", "Documentação / tutorial"),
        })
    return resources


def search_github(query, category, config, session=None):
    """Discover educational repositories with an explicit, approved SPDX license."""
    session = session or requests.Session()
    params = {
        "q": query,
        "sort": "stars",
        "order": "desc",
        "per_page": config.get("github_per_page", 10),
    }
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    response = session.get(
        GITHUB_API, params=params, headers=headers,
        timeout=config.get("request_timeout_seconds", 20)
    )
    response.raise_for_status()

    resources = []
    allowed = set(config.get("allowed_spdx_licenses", []))
    for repo in response.json().get("items", []):
        license_info = repo.get("license")
        if not is_allowed_license(license_info, allowed):
            continue

        resources.append({
            "title": repo.get("full_name") or repo.get("name") or "GitHub repository",
            "url": repo.get("html_url", ""),
            "category": category,
            "description": (repo.get("description") or "Repositório educacional no GitHub.").strip(),
            "source": "GitHub",
            "access": "Gratuito",
            "license": license_info.get("spdx_id", "Licença não identificada"),
            "kind": "Repositório / material didático",
            "stars": repo.get("stargazers_count", 0),
        })
    return resources


def collect_resources(config, session=None):
    resources = curated_resources(config)
    for search in config.get("github_searches", []):
        try:
            resources.extend(
                search_github(search["query"], search["category"], config, session=session)
            )
        except requests.RequestException as error:
            print(f"[WARN] GitHub search failed for '{search['query']}': {error}")
    return deduplicate_resources(resources)


def deduplicate_resources(resources):
    unique = {}
    for resource in resources:
        key = normalize_url(resource.get("url"))
        if key and key not in unique:
            unique[key] = resource
    return sorted(
        unique.values(),
        key=lambda item: (item.get("category", "").lower(), item.get("title", "").lower())
    )


def markdown_escape(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def render_markdown(resources, generated_at=None):
    generated_at = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Free Programming Learning Resources",
        "",
        f"> Atualizado automaticamente em: {generated_at}",
        "",
        f"**{len(resources)} recursos catalogados.**",
        "",
        "Materiais gratuitos para estudo de programação. Acesso gratuito não significa, necessariamente, licença aberta; consulte a licença e os termos de cada recurso.",
        "",
    ]

    categories = {}
    for resource in resources:
        categories.setdefault(resource.get("category", "Other"), []).append(resource)

    for category in sorted(categories, key=str.lower):
        lines.extend([f"## {category}", ""])
        for item in categories[category]:
            title = markdown_escape(item.get("title"))
            url = item.get("url", "")
            description = markdown_escape(item.get("description"))
            lines.append(f"- **[{title}]({url})**")
            if description:
                lines.append(f"  - {description}")
            lines.append(
                "  - Tipo: "
                + markdown_escape(item.get("kind", "Material didático"))
                + " | Acesso: "
                + markdown_escape(item.get("access", "Gratuito"))
                + " | Licença: "
                + markdown_escape(item.get("license", "Consulte os termos"))
            )
            lines.append(f"  - Fonte: {markdown_escape(item.get('source', ''))}")
            if item.get("stars") is not None:
                lines.append(f"  - GitHub stars: {item['stars']}")
        lines.append("")

    lines.extend([
        "---",
        "",
        "Este catálogo é gerado automaticamente. Verifique disponibilidade, conteúdo e condições de uso na fonte original.",
        "",
    ])
    return "\n".join(lines)


def main():
    config = load_config()
    resources = collect_resources(config)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(render_markdown(resources), encoding="utf-8")
    print(f"[OK] {len(resources)} recursos salvos em {OUTPUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
