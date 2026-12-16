import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

import requests

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
OUTPUT_PATH = ROOT / "data" / "resources.md"
OUTPUT_JSON_PATH = ROOT / "data" / "resources.json"
GITHUB_API = "https://api.github.com/search/repositories"
USER_AGENT = "resources-scraper/1.0"

RETRY_STATUS = {403, 429, 500, 502, 503, 504}
SECONDARY_LIMIT_MARKERS = ("secondary rate limit", "abuse detection")
SECONDARY_LIMIT_WAIT = 60
PORTUGUESE_CATEGORY = "Em português"
TIMESTAMP_RE = re.compile(r"^> Atualizado automaticamente em:.*$", re.MULTILINE)
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
MD_SPECIAL_RE = re.compile(r"([\\`*_\[\]<>|~])")


class CollectionError(Exception):
    """Coleta incompleta: o catálogo existente não deve ser sobrescrito."""


class IncompleteSearchError(requests.RequestException):
    """O GitHub respondeu 200, mas com 'incomplete_results': true em todas as tentativas."""


# ---------------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------------

def load_config(path=CONFIG_PATH):
    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


# ---------------------------------------------------------------------------
# URLs
# ---------------------------------------------------------------------------

def normalize_url(url):
    """Chave de deduplicação: ignora esquema, 'www.', barra final, fragmento e utm_*.

    O caminho preserva maiúsculas/minúsculas, pois pode ser case-sensitive.
    """
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return raw.rstrip("/")

    host = (parts.hostname or "").lower()
    if not host:
        return raw.rstrip("/")
    if host.startswith("www."):
        host = host[4:]

    port_part = f":{port}" if port and port not in (80, 443) else ""
    path = parts.path.rstrip("/")
    if host == "github.com":
        path = path.lower()  # dono e nome de repositório não diferenciam maiúsculas
    query_items = sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
    )
    query = urlencode(query_items)
    return f"{host}{port_part}{path}" + (f"?{query}" if query else "")


def is_safe_url(url):
    """Só aceita http(s) com host, bloqueando javascript:, data: etc."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def safe_link_target(url):
    """Evita que espaços e parênteses quebrem a sintaxe [titulo](url)."""
    return (
        (url or "").strip()
        .replace(" ", "%20")
        .replace("(", "%28")
        .replace(")", "%29")
        .replace("<", "%3C")
        .replace(">", "%3E")
    )


# ---------------------------------------------------------------------------
# Filtros e utilidades
# ---------------------------------------------------------------------------

def is_allowed_license(license_info, allowed_licenses):
    if not license_info:
        return False
    spdx_id = license_info.get("spdx_id")
    return bool(spdx_id and spdx_id in allowed_licenses)


def parse_github_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def collapse_whitespace(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def truncate(text, limit=300):
    text = collapse_whitespace(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def stars_floor(count):
    """Limite inferior da faixa de estrelas, para não gerar commit a cada estrela nova."""
    count = int(count or 0)
    if count >= 1000:
        return count // 1000 * 1000
    if count >= 100:
        return count // 100 * 100
    return count // 10 * 10


def format_stars(count):
    floor = stars_floor(count)
    return f"{floor // 1000}k+" if floor >= 1000 else f"{floor}+"


def matches_any_term(text, terms):
    """Correspondência por palavra inteira ('crypto' não casa com 'cryptography')."""
    haystack = str(text or "").lower()
    for term in terms:
        pattern = r"(?<![a-z0-9])" + re.escape(str(term).lower()) + r"(?![a-z0-9])"
        if re.search(pattern, haystack):
            return True
    return False


def matches_exclude_term(value, terms, exceptions=()):
    """Termo delimitado por separadores, com plural opcional.

    'agent' casa com 'ai-agents', mas não com 'reagent'. As exceções (ex.: 'user-agent')
    são removidas do texto antes da comparação. '_' e '-' são equivalentes.
    """
    def normalize(text):
        return str(text or "").lower().replace("_", "-")

    def pattern(term):
        core = re.escape(normalize(term).strip("-"))
        return r"(?<![a-z0-9])" + core + r"s?(?![a-z0-9])"

    text = normalize(value)
    for exception in exceptions:
        text = re.sub(pattern(exception), " ", text)
    return any(re.search(pattern(term), text) for term in terms)


def is_mostly_latin(text, max_non_latin_ratio=0.15):
    """False para descrições majoritariamente em CJK, cirílico etc. Sem letras = aceita."""
    letters = [char for char in str(text or "") if char.isalpha()]
    if not letters:
        return True
    non_latin = sum(1 for char in letters if ord(char) > 0x024F)
    return non_latin / len(letters) <= max_non_latin_ratio


def passes_quality_filters(repo, config, now=None):
    """Descarta arquivados, forks, sem descrição, antigos, poucos stars e listas/dumps."""
    now = now or datetime.now(timezone.utc)

    if repo.get("archived") or repo.get("fork") or repo.get("disabled"):
        return False
    if (repo.get("stargazers_count") or 0) < config.get("min_stars", 0):
        return False
    if not collapse_whitespace(repo.get("description")):
        return False
    if not is_mostly_latin(repo.get("description")):
        return False

    # Assuntos fora de escopo (cripto, trading, hacking) e marcadores de espanhol.
    text_terms = config.get("exclude_text_terms", [])
    if text_terms:
        searchable = " ".join([
            repo.get("full_name") or "",
            repo.get("description") or "",
            *(repo.get("topics") or []),
        ])
        if matches_any_term(searchable, text_terms):
            return False

    # Exige ao menos um tópico educacional: separa material de estudo de frameworks e ferramentas.
    required = {str(topic).lower() for topic in config.get("required_topics", [])}
    if required:
        topics = {str(topic).lower() for topic in (repo.get("topics") or [])}
        if not required & topics:
            return False

    exclude_terms = config.get("exclude_terms", [])
    exceptions = config.get("exclude_term_exceptions", [])
    for value in [repo.get("full_name") or "", *(repo.get("topics") or [])]:
        if matches_exclude_term(value, exclude_terms, exceptions):
            return False

    max_days = config.get("max_days_since_push")
    if max_days:
        pushed = parse_github_date(repo.get("pushed_at"))
        if pushed is None or pushed < now - timedelta(days=int(max_days)):
            return False
    return True


# ---------------------------------------------------------------------------
# HTTP com retry/backoff
# ---------------------------------------------------------------------------

def _retry_wait(response, attempt, backoff):
    """Segundos até a próxima tentativa, ou None quando não vale a pena tentar de novo."""
    headers = {str(k).lower(): v for k, v in (response.headers or {}).items()}
    body = str(getattr(response, "text", "") or "").lower()

    retry_after = headers.get("retry-after")
    if retry_after is not None and str(retry_after).isdigit():
        return int(retry_after)

    if response.status_code in (403, 429) and str(headers.get("x-ratelimit-remaining")) == "0":
        reset = headers.get("x-ratelimit-reset")
        if reset is not None and str(reset).isdigit():
            return max(0, int(reset) - int(time.time())) + 1
        return backoff * (2 ** attempt)

    if response.status_code in (403, 429) and any(m in body for m in SECONDARY_LIMIT_MARKERS):
        return SECONDARY_LIMIT_WAIT * (2 ** attempt)

    if response.status_code == 403:
        return None  # 403 "de verdade" (sem sinal de rate limit): repetir não adianta
    return backoff * (2 ** attempt)


def get_with_retry(session, url, *, params=None, headers=None, timeout=20,
                   retries=3, backoff=2.0, max_wait=30, sleep=time.sleep):
    attempt = 0
    while True:
        try:
            response = session.get(url, params=params, headers=headers, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout):
            if attempt >= retries:
                raise
            sleep(min(backoff * (2 ** attempt), max_wait))
        else:
            if response.status_code not in RETRY_STATUS:
                response.raise_for_status()
                return response
            wait = _retry_wait(response, attempt, backoff)
            if wait is None or wait > max_wait or attempt >= retries:
                raise requests.HTTPError(
                    f"HTTP {response.status_code} em {url}", response=response
                )
            sleep(wait)
        attempt += 1


# ---------------------------------------------------------------------------
# Coleta
# ---------------------------------------------------------------------------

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
            "origin": "curated",
        })
    return resources


def build_query(query, config, now=None):
    """Acrescenta qualificadores no servidor. A licença é filtrada no código (allowlist)."""
    now = now or datetime.now(timezone.utc)
    parts = [query, "archived:false"]
    min_stars = config.get("min_stars")
    if min_stars:
        parts.append(f"stars:>={int(min_stars)}")
    max_days = config.get("max_days_since_push")
    if max_days:
        cutoff = now - timedelta(days=int(max_days))
        parts.append(f"pushed:>={cutoff.strftime('%Y-%m-%d')}")
    return " ".join(parts)


def search_github(query, category, config, session=None, sleep=time.sleep, now=None, limit=None):
    """Descobre repositórios educacionais com licença aprovada e filtros de qualidade."""
    session = session or requests.Session()
    now = now or datetime.now(timezone.utc)

    params = {
        "q": build_query(query, config, now),
        "sort": "stars",
        "order": "desc",
        "per_page": config.get("github_per_page", 50),
    }
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": USER_AGENT,
    }
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    retries = config.get("max_retries", 3)
    backoff = config.get("retry_backoff_seconds", 2)
    max_wait = config.get("max_retry_wait_seconds", 30)
    for attempt in range(retries + 1):
        response = get_with_retry(
            session, GITHUB_API, params=params, headers=headers,
            timeout=config.get("request_timeout_seconds", 20),
            retries=retries, backoff=backoff, max_wait=max_wait, sleep=sleep,
        )
        payload = response.json()
        if not payload.get("incomplete_results"):
            break
        if attempt < retries:
            sleep(min(backoff * (2 ** attempt), max_wait))
    else:
        raise IncompleteSearchError(
            f"resultados incompletos (incomplete_results) após {retries + 1} tentativa(s)"
        )

    resources = []
    allowed = set(config.get("allowed_spdx_licenses", []))
    for repo in payload.get("items", []):
        license_info = repo.get("license")
        if not is_allowed_license(license_info, allowed):
            continue
        if not passes_quality_filters(repo, config, now):
            continue

        resources.append({
            "title": repo.get("full_name") or repo.get("name") or "Repositório do GitHub",
            "url": repo.get("html_url", ""),
            "category": category,
            "description": truncate(repo.get("description") or ""),
            "source": "GitHub",
            "access": "Gratuito",
            "license": license_info.get("spdx_id", "Licença não identificada"),
            "kind": "Repositório / material didático",
            "stars": repo.get("stargazers_count", 0),
            "origin": "github",
        })

    # A API já devolve por estrelas; o corte mantém os melhores e evita uma categoria dominar o catálogo.
    if limit:
        resources = resources[: int(limit)]
    return resources


def collect_resources(config, session=None, sleep=time.sleep):
    """Qualquer falha de busca aborta a coleta (CollectionError) em vez de encolher o catálogo."""
    session = session or requests.Session()
    resources = curated_resources(config)
    searches = config.get("github_searches", [])
    delay = config.get("request_delay_seconds", 1)

    for index, search in enumerate(searches):
        if index and delay:
            sleep(delay)
        try:
            found = search_github(
                search["query"], search["category"], config,
                session=session, sleep=sleep,
                limit=search.get("max_results", config.get("github_max_per_search")),
            )
        except requests.RequestException as error:
            # A coleta será descartada de qualquer forma: não gasta tempo nas buscas restantes.
            raise CollectionError(
                f"Falha na busca do GitHub '{search['query']}': {error}"
            ) from error
        resources.extend(found)

    resources = deduplicate_resources(resources)
    github_count = sum(1 for r in resources if r.get("origin") == "github")
    minimum = config.get("min_github_resources", 0)
    if searches and github_count < minimum:
        raise CollectionError(
            f"Apenas {github_count} repositórios do GitHub passaram nos filtros "
            f"(mínimo esperado: {minimum}). Resultado suspeito; catálogo mantido."
        )
    return resources


def deduplicate_resources(resources):
    """Remove duplicados e ordena: categoria, curados A-Z, depois GitHub por faixa de stars e título.

    Em duplicados, curados vencem; entre repositórios do GitHub, vence a categoria em português.
    A ordenação usa a faixa (e não o valor exato) para que poucas estrelas novas não gerem commit.
    """
    unique = {}
    for resource in resources:
        url = resource.get("url")
        key = normalize_url(url)
        if not key or not is_safe_url(url):
            continue
        current = unique.get(key)
        if current is None or (
            current.get("origin") == resource.get("origin") == "github"
            and resource.get("category") == PORTUGUESE_CATEGORY
            and current.get("category") != PORTUGUESE_CATEGORY
        ):
            unique[key] = resource

    def sort_key(item):
        is_github = item.get("origin") == "github"
        return (
            (item.get("category") or "").lower(),
            1 if is_github else 0,
            -stars_floor(item.get("stars")),
            (item.get("title") or "").lower(),
        )

    return sorted(unique.values(), key=sort_key)


def check_links(resources, session, timeout=20):
    """Verifica links dos recursos curados. Retorna [(url, motivo)]. Apenas informativo."""
    broken = []
    for resource in resources:
        if resource.get("origin") == "github":
            continue
        url = resource.get("url", "")
        try:
            response = session.head(url, allow_redirects=True, timeout=timeout)
            if response.status_code in (403, 405, 501):
                response = session.get(url, stream=True, allow_redirects=True, timeout=timeout)
                response.close()
            status = response.status_code
        except requests.RequestException as error:
            broken.append((url, str(error)))
            continue
        # 401/403/429 costumam ser bloqueio de bot, não link quebrado
        if status >= 400 and status not in (401, 403, 429):
            broken.append((url, f"HTTP {status}"))
    return broken


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------

def markdown_escape(value):
    """Normaliza espaços e escapa caracteres que alterariam a renderização."""
    text = CONTROL_RE.sub("", collapse_whitespace(value))
    return MD_SPECIAL_RE.sub(r"\\\1", text)


def strip_timestamp(text):
    return TIMESTAMP_RE.sub("", text)


def render_markdown(resources, generated_at=None):
    generated_at = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    resources = [r for r in resources if is_safe_url(r.get("url"))]

    lines = [
        "# Recursos Gratuitos para Aprender Programação",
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
        categories.setdefault(resource.get("category") or "Outros", []).append(resource)

    for category in sorted(categories, key=str.lower):
        lines.extend([f"## {markdown_escape(category)}", ""])
        for item in categories[category]:
            title = markdown_escape(item.get("title"))
            url = safe_link_target(item.get("url", ""))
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
                lines.append(f"  - Estrelas no GitHub: {format_stars(item['stars'])}")
        lines.append("")

    lines.extend([
        "---",
        "",
        "Este catálogo é gerado automaticamente. Verifique disponibilidade, conteúdo e condições de uso na fonte original.",
        "",
    ])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------

def render_json(resources, generated_at=None):
    """Mesmos recursos do Markdown, em formato consumível por sites/scripts.

    'stars_min' é o limite inferior da faixa (mesma regra do Markdown); null para curados.
    """
    generated_at = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    items = []
    for resource in resources:
        if not is_safe_url(resource.get("url")):
            continue
        stars = resource.get("stars")
        items.append({
            "title": collapse_whitespace(resource.get("title")),
            "url": (resource.get("url") or "").strip(),
            "category": collapse_whitespace(resource.get("category")) or "Outros",
            "description": collapse_whitespace(resource.get("description")),
            "kind": collapse_whitespace(resource.get("kind")),
            "access": collapse_whitespace(resource.get("access")),
            "license": collapse_whitespace(resource.get("license")),
            "source": collapse_whitespace(resource.get("source")),
            "origin": resource.get("origin", "curated"),
            "stars_min": stars_floor(stars) if stars is not None else None,
        })
    payload = {"generated_at": generated_at, "total": len(items), "resources": items}
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def strip_json_timestamp(text):
    """Para comparação: remove generated_at; texto inválido é comparado como veio."""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if isinstance(data, dict):
        data.pop("generated_at", None)
    return data


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------

def _display_path(path):
    try:
        return path.relative_to(ROOT)
    except ValueError:
        return path


def write_if_changed(path, content, normalize):
    """Grava só se o conteúdo mudou (ignorando a data de geração). Retorna True se gravou."""
    if path.exists():
        current = path.read_text(encoding="utf-8")
        if normalize(current) == normalize(content):
            return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write(content)
    return True


def main():
    config = load_config()
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT

    try:
        resources = collect_resources(config, session=session)
    except CollectionError as error:
        print(
            f"[ERRO] Coleta incompleta. Catálogo mantido sem alterações.\n{error}",
            file=sys.stderr,
        )
        return 1

    if config.get("check_curated_links", False):
        timeout = config.get("request_timeout_seconds", 20)
        for url, reason in check_links(resources, session, timeout=timeout):
            print(f"[AVISO] Link possivelmente quebrado: {url} ({reason})")

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    outputs = [
        (OUTPUT_PATH, render_markdown(resources, generated_at), strip_timestamp),
        (OUTPUT_JSON_PATH, render_json(resources, generated_at), strip_json_timestamp),
    ]
    for path, content, normalize in outputs:
        if write_if_changed(path, content, normalize):
            print(f"[OK] {len(resources)} recursos salvos em {_display_path(path)}")
        else:
            print(f"[OK] Sem mudanças em {_display_path(path)}; arquivo mantido.")
    return 0


if __name__ == "__main__":
    sys.exit(main())