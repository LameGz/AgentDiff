"""agentdiff HTTP 服务：webhook 触发 + SSE 事件流 + 网页树视图。

入口(供 Hermes/Codex/飞书/任何系统调用):
  POST /api/run          {"template": "fullstack-design", "requirement": "..."}
  GET  /api/runs         运行列表
  GET  /api/runs/{id}    单次状态+产物路径
  GET  /api/events/{id}  SSE 事件流(先回放后直播)
  GET  /api/runs/{id}/result   最终交付包(markdown)
  GET  /                 网页树视图
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from .env import setting

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from typing import Optional
from pathlib import Path

import yaml
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from sse_starlette.sse import EventSourceResponse

from . import events, orchestrator, router as router_mod, session as session_mod, skills as skills_mod
from . import run_control
from . import __version__
from . import paths as paths_mod
from . import free_channels, prd_audit, graph_memory, memory_lifecycle, dream_bridge
from . import projects

DATA_BASE = setting("DATA", "/data")
CONFIG_PATH = setting("CONFIG", paths_mod.DEFAULT_CONFIG)

@asynccontextmanager
async def _lifespan(app):
    with memory_lifecycle.observe(DATA_BASE):
        yield


app = FastAPI(title="AgentDiff", version=__version__, lifespan=_lifespan)


@app.middleware('http')
async def _session_ids(request, call_next):
    """Validate decoded session IDs before any reader, writer or SSE endpoint."""
    parts = request.url.path.split('/')
    if len(parts) >= 4 and parts[1] == 'api' and parts[2] in ('session', 'sessions'):
        try:
            session_mod._path(DATA_BASE, parts[3])
        except ValueError as exc:
            return JSONResponse({'detail': str(exc)}, status_code=400)
    return await call_next(request)


app.include_router(free_channels.make_router(DATA_BASE))
app.include_router(graph_memory.make_router(DATA_BASE))
app.include_router(prd_audit.make_router(DATA_BASE, lambda: router_mod.Router(router_mod.load_providers(CONFIG_PATH))))
app.include_router(dream_bridge.make_router(DATA_BASE))
from fastapi.staticfiles import StaticFiles

# 静态资源(Next.js 静态导出产物 out/): /_next chunk + /vs(monaco 本地化)。
# 存在性守卫: 未构建前端时服务仍可起(只回 legacy 单文件版)。
_WEB_OUT = os.path.join(os.path.dirname(__file__), "..", "web", "out")
for _seg in ("_next", "vs"):
    _dir = os.path.join(_WEB_OUT, _seg)
    if os.path.isdir(_dir):
        app.mount("/" + _seg, StaticFiles(directory=_dir), name=_seg)
_runner: Optional[orchestrator.Runner] = None


@app.middleware("http")
async def _api_no_store(request, call_next):
    """API 响应一律 no-store: 浏览器对无缓存头的 GET 可能复用旧响应,
    表现为「保存成功但列表没变」的间歇性假故障(SSE 流同理不缓存)。"""
    r = await call_next(request)
    if request.url.path.startswith(("/api/", "/docs")):
        r.headers["Cache-Control"] = "no-store"
    return r


def runner() -> orchestrator.Runner:
    """每次运行重载 providers: 设置页保存的 key/模型无需重启即时生效。"""
    return orchestrator.Runner(DATA_BASE, router_mod.Router(router_mod.load_providers(CONFIG_PATH)))


app.include_router(projects.make_router(DATA_BASE, runner))


@app.post("/api/run")
def start_run(body: dict):
    requirement = str(body.get("requirement") or "").strip()
    if not requirement:
        raise HTTPException(400, "requirement 必填")
    usable = [p for p in router_mod.load_providers(CONFIG_PATH).values()
              if p.usable and p.kind != "image"]
    if not usable:  # 部署前置: 没配任何模型 key 就明确拒绝, 给填写指引
        raise HTTPException(400, "模型 key 未配置——看 GET /api/setup 的 missing_keys; "
                                 "①设环境变量(见 secrets.env.example) ②或开设置页从目录添加")
    flow = body.get("flow")
    packs = [str(p) for p in (body.get("packs") or []) if str(p).strip()] or None
    if isinstance(flow, list) and flow:  # 可视化编排: skill 点选序列
        reg = skills_mod.load_skills(DATA_BASE)
        steps = []
        for item in flow:
            sk = reg.get(str(item.get("skill") or ""))
            if not sk:
                raise HTTPException(400, f"未知 skill: {item.get('skill')}")
            steps.append({
                "id": sk["id"], "title": sk["name"],
                "kind": "review" if sk.get("cat") == "审计" else "prompt",
                "role": item.get("role") or sk.get("role", "worker"),
                "provider": item.get("provider") or sk.get("provider") or None,
                "system": sk["system"], "task": sk["task"],
            })
        run_id = runner().start_flow(steps, requirement, pinned_packs=packs)
        return {"run_id": run_id, "events": f"/api/events/{run_id}"}
    template = str(body.get("template") or "").strip()
    if not template:  # 不给模板: 主脑首步编排, 人的点选=偏好(软建议)
        prefs = [str(p) for p in (body.get('preferences') or []) if isinstance(p, str) and p.strip()]
        if not prefs:
            prefs = [p for p in (flow or []) if isinstance(p, str)]
        try:
            run_id = runner().start_auto(requirement, preferences=prefs, pinned_packs=packs)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"run_id": run_id, "auto": True, "events": f"/api/events/{run_id}"}
    try:
        run_id = runner().start(template, requirement, resume_run_id=(str(body.get("resume") or "").strip() or None),
                                pinned_packs=packs)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"run_id": run_id, "events": f"/api/events/{run_id}"}


@app.post("/api/runs/{run_id}/revise")
def revise_run(run_id: str, body: dict):
    """工作层二次修改: 对单个产物下修改意见,低一档模型修订,不重跑全链。"""
    step = str(body.get("step") or "").strip()
    instruction = str(body.get("instruction") or "").strip()
    if not step or not instruction:
        raise HTTPException(400, "step 与 instruction 必填")
    try:
        return runner().revise(
            run_id, step, instruction,
            tier=(str(body.get("tier") or "").strip() or None),
            provider=(str(body.get("provider") or "").strip() or None),
            propagate=bool(body.get("propagate")))
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/runs/{run_id}/delete")
def delete_run(run_id: str):
    """归档删除: state 打 archived 标记, UI 不再显示(磁盘数据保留)。"""
    state_path = os.path.join(DATA_BASE, "runs", run_id, "state.json")
    if not os.path.exists(state_path):
        raise HTTPException(404, "run 不存在: " + run_id)
    with open(state_path, encoding="utf-8") as fh:
        st = json.load(fh)
    st["archived"] = True
    with open(state_path, "w", encoding="utf-8") as fh:
        json.dump(st, fh, ensure_ascii=False, indent=1)
    return {"ok": True}


@app.post("/api/runs/{run_id}/kill")
def kill_run(run_id: str):
    """终止进行中的 run: 打 cancelled 标记, 编排器下一步骤边界感知并停。"""
    try:
        directory = run_control.run_path(DATA_BASE, run_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    # start returns an ID before the initial model gate writes state.json.
    # The requirement is already durable at that point, so cancellation must work.
    if not (directory / 'state.json').is_file() and not (directory / 'requirement.txt').is_file():
        raise HTTPException(404, "run 不存在: " + run_id)
    run_control.request_cancel(DATA_BASE, run_id)
    return {"ok": True}


@app.get("/api/runs")
def list_runs():
    base = os.path.join(DATA_BASE, "runs")
    items = []
    if os.path.isdir(base):
        for name in sorted(os.listdir(base), reverse=True):
            state_path = os.path.join(base, name, "state.json")
            if not os.path.exists(state_path):
                continue
            try:
                if json.load(open(state_path, encoding="utf-8")).get("archived"):
                    continue
            except Exception:
                pass
            with open(state_path, encoding="utf-8") as fh:
                state = json.load(fh)
            items.append({"run_id": name, **state})
    return {"runs": items[:50]}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    state_path = os.path.join(DATA_BASE, "runs", run_id, "state.json")
    if not os.path.exists(state_path):
        raise HTTPException(404, "run 不存在")
    with open(state_path, encoding="utf-8") as fh:
        state = json.load(fh)
    rd = os.path.join(DATA_BASE, "runs", run_id)
    state["artifacts"] = sorted(f for f in os.listdir(rd) if f.endswith(".md"))
    return state


@app.get("/api/runs/{run_id}/result")
def get_result(run_id: str):
    path = os.path.join(DATA_BASE, "runs", run_id, "result.md")
    if not os.path.exists(path):
        raise HTTPException(404, "尚未完成")
    return PlainTextResponse(open(path, encoding="utf-8").read(), media_type="text/markdown")


@app.get('/data/images/{filename}')
def generated_image(filename: str):
    if not re.fullmatch(r'\d{8}T\d{6}-[a-f0-9]{6}\.png', filename):
        raise HTTPException(404, '图片不存在')
    root = Path(DATA_BASE).resolve()
    directory = (root / 'images').resolve()
    image = (directory / filename).resolve()
    if directory.parent != root or image.parent != directory or not image.is_file():
        raise HTTPException(404, '图片不存在')
    return FileResponse(image, media_type='image/png')


@app.get("/api/skills")
def get_skills():
    reg = skills_mod.load_skills(DATA_BASE)
    return {"cats": skills_mod.categorized(reg, skills_mod.load_user_cats(DATA_BASE))}


def _gh_opener() -> "urllib.request.OpenerDirector":
    """GitHub 拉取专用 opener(带代理), 只服务 import-url 的 raw/api 请求。

    代理探测优先级: AGENTDIFF_PROXY > https_proxy/HTTPS_PROXY 环境变量 >
    Windows 系统代理注册表(开了 Clash 系统代理的机器, 服务进程自动跟随——
    国内直连 raw.githubusercontent.com 不通, 技能导入全灭)。模型 API 多为
    国内端点, 不走这个 opener, 不受代理影响。
    """
    import urllib.request
    proxy = (setting("PROXY")
             or os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY"))
    if not proxy and sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
                if winreg.QueryValueEx(k, "ProxyEnable")[0] == 1:
                    server = str(winreg.QueryValueEx(k, "ProxyServer")[0] or "").strip()
                    if server and "=" not in server:  # 全局形如 127.0.0.1:7897; 分协议形式罕见, 跳过
                        proxy = server if "://" in server else "http://" + server
        except Exception:  # noqa: BLE001 — 注册表读不到按无代理直连
            pass
    handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {})
    return urllib.request.build_opener(handler)


def _gh_channels() -> list:
    """GitHub 拉取通道: 代理优先 + 直连兜底。

    两个通道出口 IP 不同, GitHub 匿名限流(60 次/h)配额各自独立——代理通道
    被烧光时直连往往还有余额(反之亦然)。无代理环境下只有一个直连通道。
    """
    import urllib.request
    chans = [_gh_opener()]
    ph = [h for h in chans[0].handlers if type(h).__name__ == "ProxyHandler"]
    if ph and ph[0].proxies:
        chans.append(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    return chans


@app.post("/api/skills/import-url")
def import_skill_url(body: dict):
    """从 GitHub 导入技能: 仓库/目录/SKILL.md 三种 URL, 自动拉 raw 并按目录名分类。

    网络: git trees API 一次拿整棵文件树(不再逐层 contents 探测, 匿名限流
    60 次/h 烧不起), raw 逐文件拉; 代理/直连双通道自动换路(出口 IP 的限流
    配额独立)。AGENTDIFF_GH_TOKEN 可选(60/h → 5000/h)。
    """
    import re as _re
    import urllib.request
    url = str(body.get("url") or "").strip()
    if not url:
        raise HTTPException(400, "url 必填")
    m = _re.match(r"https://github[.]com/([\w.-]+)/([\w.-]+)(?:/tree/([^/]+)(.*))?/?$", url)
    blob = _re.match(r"https://github[.]com/([\w.-]+)/([\w.-]+)/blob/([^/]+)/(.+)", url)
    raw_base = "https://raw.githubusercontent.com"
    channels = _gh_channels()
    imported, errors, skipped = [], [], []

    def _headers() -> dict:
        h = {"User-Agent": "agentdiff/1.0"}
        tok = setting("GH_TOKEN")
        if tok:
            h["Authorization"] = "Bearer " + tok
        return h

    def _gh_get(u: str, as_json: bool = False):
        """多通道拉取: 限流(403/429)/网络错误换下一通道, 全挂抛最后异常。"""
        last: Exception | None = None
        for i, ch in enumerate(channels):
            try:
                with ch.open(urllib.request.Request(u, headers=_headers()), timeout=20) as r:
                    data = r.read().decode("utf-8", "replace")
                    return json.loads(data) if as_json else data
            except urllib.error.HTTPError as e:
                if e.code in (403, 429) and i < len(channels) - 1:
                    last = e
                    continue  # 限流→换通道(另一出口 IP 配额独立)
                raise
            except Exception as e:  # noqa: BLE001 — 超时/SSL 中断→换通道
                last = e
                if i == len(channels) - 1:
                    raise
        raise last  # pragma: no cover — 循环必然 return/raise

    def _register(text: str, cat: str) -> None:
        entry = skills_mod.parse_skill_md(text)
        entry["cat"] = cat
        entry["added_by"] = "github"
        reg = skills_mod.load_skills(DATA_BASE)
        if skills_mod.upsert_skill(reg, entry) == "skipped":
            skipped.append(entry["id"])  # 已存在不重复导入(幂等), 计数回给前端
            return
        skills_mod.save_skills(DATA_BASE, reg)
        cats = skills_mod.load_user_cats(DATA_BASE)
        if entry["cat"] not in skills_mod.CAT_ORDER and entry["cat"] not in cats:
            cats.append(entry["cat"])
            skills_mod.save_user_cats(DATA_BASE, cats)
        imported.append(entry)

    try:
        if blob:
            owner, repo, ref, path = blob.groups()
            text = _gh_get(raw_base + "/" + owner + "/" + repo + "/" + ref + "/" + path)
            _register(text, cat=str(body.get("cat") or "导入"))
        elif m:
            owner, repo, ref, rest = m.groups()
            ref = ref or "main"
            subtree = (rest or "").strip("/")

            def _tree(branch: str):
                return _gh_get("https://api.github.com/repos/" + owner + "/" + repo
                               + "/git/trees/" + branch + "?recursive=1", as_json=True)

            try:
                tree = _tree(ref)
            except urllib.error.HTTPError as he:
                if he.code == 404 and ref == "main":  # 默认分支是 master 的老仓库
                    ref = "master"
                    tree = _tree(ref)
                else:
                    raise
            paths = [t.get("path", "") for t in tree.get("tree", [])
                     if t.get("type") == "blob" and t.get("path", "").endswith("SKILL.md")]
            if subtree:
                paths = [p for p in paths if p.startswith(subtree + "/")]
            for p in paths[:60]:
                try:
                    text = _gh_get(raw_base + "/" + owner + "/" + repo + "/" + ref + "/" + p)
                    # 分类: 子目录名(两层取最末段); 仓库根文件用调用方指定或「导入」
                    cat = str(body.get("cat") or
                              (p.rsplit("/", 1)[0].rsplit("/", 1)[-1] if "/" in p else "导入"))
                    _register(text, cat=cat)
                except Exception as exc:  # noqa: BLE001 — 单文件失败不挡整批
                    errors.append(p + ": " + str(exc))
            if not imported and not paths and not skipped:
                raise HTTPException(404, "仓库里没有 SKILL.md" + (": " + subtree if subtree else ""))
        else:
            raise HTTPException(400, "URL 不像 GitHub 仓库/目录/SKILL.md 链接")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            502, "GitHub 拉取失败: " + str(exc)
            + " | 提示: ①匿名限流 60 次/小时, 可设 AGENTDIFF_GH_TOKEN 提到 5000/h"
              " ②国内网络设 AGENTDIFF_PROXY=http://127.0.0.1:代理端口 或开系统代理(Win 自动探测)") from exc
    return {"ok": True, "imported": imported, "errors": errors, "skipped": skipped}


@app.post("/api/skills/import")
def import_skill(body: dict):
    """导入外部 SKILL.md(GitHub 现成技能包)→ 注册为装备包(mode: pack)。"""
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "text 必填(SKILL.md 全文)")
    try:
        entry = skills_mod.parse_skill_md(text)
        entry["added_by"] = str(body.get("added_by") or "human")[:40]
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    reg = skills_mod.load_skills(DATA_BASE)
    if skills_mod.upsert_skill(reg, entry) == "skipped":
        raise HTTPException(409, f"同名技能已存在: {entry['id']}(未重复导入)")
    skills_mod.save_skills(DATA_BASE, reg)
    return {"ok": True, "skill": entry}


@app.get("/api/health")
def health():
    """连通检查: 服务活着即 200。agent/前端用它判断"连接成功"。"""
    return {"ok": True, "service": "agentdiff", "version": app.version}


@app.get("/api/setup")
def setup_status():
    """部署引导: 配置完成度清单。克隆→启动→看这里缺什么→填 key→ready。"""
    providers = router_mod.load_providers(CONFIG_PATH)
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    missing_keys, rows = [], []
    for name, spec in (cfg.get("providers") or {}).items():
        if spec.get("kind") not in (None, "api"):
            continue  # cli/image 不吃 key
        env = str(spec.get("key_env") or "")
        has = bool(os.environ.get(env)) or bool(providers.get(name) and providers[name].usable)
        if env and env not in missing_keys and not has:
            missing_keys.append(env)
        rows.append({"name": name, "tier": (providers.get(name) or router_mod.Provider(
            name=name, base_url="", api_key="", model="")).tier,
            "key_env": env, "has_key": has})
    jev = bool(os.environ.get("JEVMODEL_API_KEY") or os.environ.get("JEV_API_KEY")
               or os.environ.get("OPENROUTER_API_KEY") or _load_jev_key())
    from .presets import PROVIDER_PRESETS
    usable = [p for p in providers.values() if p.usable and p.kind != "image"]
    has_api = any(p.kind == "api" for p in usable)
    has_cli = any(p.kind == "cli" for p in usable)
    hint = ("配置就绪, 直接 POST /api/run 开干" if has_api else
            ("只有 CLI 执行器可用——API key 全缺, LLM 步骤会失败; "
             if has_cli else "缺模型 key: ") +
            (", ".join(missing_keys) or "至少配一家") +
            " —— ①设环境变量(见 secrets.env.example) ②或开设置页从目录添加") if not has_api else            "配置就绪, 直接 POST /api/run 开干"
    return {
        "ready": bool(usable),
        "has_api": has_api,
        "has_cli": has_cli,
        "providers": rows,
        "missing_keys": missing_keys,
        "presets": len(PROVIDER_PRESETS),
        "jev": jev,
        "skills": len(skills_mod.load_skills(DATA_BASE)),
        "workflows": [w["name"] for w in orchestrator.list_workflows()],
        "hint": hint,
    }


@app.get("/api/provider-presets")
def provider_presets():
    """现成模型服务提供商目录(来源: OpenClaw 官方文档+各家公开文档)。"""
    from .presets import PROVIDER_PRESETS
    return {"presets": PROVIDER_PRESETS}


@app.post("/api/skills/create")
def create_skill(body: dict):
    """用户自建技能: 新建右栏卡片(类型=文件夹,可填新类型即建新文件夹)。"""
    try:
        entry = skills_mod.make_skill(
            str(body.get("name") or ""), str(body.get("cat") or ""),
            str(body.get("mode") or "call"), str(body.get("task") or ""),
            str(body.get("system") or ""), body.get("triggers"),
            added_by=str(body.get("added_by") or "human"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    reg = skills_mod.load_skills(DATA_BASE)
    base_id, n = entry["id"], 2
    while entry["id"] in reg:
        entry["id"] = f"{base_id}-{n}"
        n += 1
    reg[entry["id"]] = entry
    skills_mod.save_skills(DATA_BASE, reg)
    cats = skills_mod.load_user_cats(DATA_BASE)
    if entry["cat"] not in skills_mod.CAT_ORDER and entry["cat"] not in cats:
        cats.append(entry["cat"])
        skills_mod.save_user_cats(DATA_BASE, cats)
    return {"ok": True, "skill": entry}


@app.post("/api/skills/cats")
def add_skill_cat(body: dict):
    """新建分类(文件夹)。空分类也持久化,右栏立即出现。desc=文件夹描述(喂 Jev 路由)。"""
    cat = str(body.get("cat") or "").strip()
    if not cat:
        raise HTTPException(400, "cat 必填")
    cats = skills_mod.load_user_cats(DATA_BASE)
    if cat not in cats and cat not in skills_mod.CAT_ORDER:
        cats.append(cat)
        skills_mod.save_user_cats(DATA_BASE, cats)
    if body.get("desc") is not None:
        _save_cat_desc(cat, str(body.get("desc") or "").strip())
    return {"ok": True, "cats": cats}


@app.post("/api/skills/cats/delete")
def delete_skill_cat(body: dict):
    """删除空文件夹(用户自建的)。非空挡删——先清空技能; 内置分类不可删。"""
    cat = str(body.get("cat") or "").strip()
    if not cat:
        raise HTTPException(400, "cat 必填")
    if cat in skills_mod.CAT_ORDER:
        raise HTTPException(400, "内置分类不可删")
    reg = skills_mod.load_skills(DATA_BASE)
    alive = [s for s in reg.values() if s.get("cat") == cat and not s.get("deleted")]
    if alive:
        raise HTTPException(400, f"文件夹还有 {len(alive)} 个技能, 先清空再删")
    cats = skills_mod.load_user_cats(DATA_BASE)
    if cat in cats:
        cats.remove(cat)
        skills_mod.save_user_cats(DATA_BASE, cats)
    _save_cat_desc(cat, "")  # 描述一并清掉
    return {"ok": True, "cats": cats}


def _cats_desc_path() -> str:
    return os.path.join(DATA_BASE, "skill_cats_desc.json")


def _load_cat_descs() -> dict:
    try:
        with open(_cats_desc_path(), encoding="utf-8") as fh:
            return json.load(fh) or {}
    except Exception:  # noqa: BLE001
        return {}


def _save_cat_desc(cat: str, desc: str) -> None:
    os.makedirs(DATA_BASE, exist_ok=True)
    descs = _load_cat_descs()
    if desc:
        descs[cat] = desc
    else:
        descs.pop(cat, None)
    with open(_cats_desc_path(), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(descs, fh, ensure_ascii=False, indent=1)


@app.get("/api/skills/cats-desc")
def get_cats_desc():
    """文件夹描述表 {文件夹: 描述}——Jev 技能路由的强信号。"""
    return {"descs": _load_cat_descs()}


@app.post("/api/skills/cats-desc")
def save_cats_desc(body: dict):
    """写单条文件夹描述: {cat, desc}。"""
    cat = str(body.get("cat") or "").strip()
    if not cat:
        raise HTTPException(400, "cat 必填")
    _save_cat_desc(cat, str(body.get("desc") or "").strip())
    return {"ok": True}


@app.post("/api/skills/move")
def move_skill(body: dict):
    """改技能分类(= 在文件夹之间移动); 目标分类不存在则自动建。"""
    sid = str(body.get("skill") or "").strip()
    cat = str(body.get("cat") or "").strip()
    reg = skills_mod.load_skills(DATA_BASE)
    if sid not in reg or reg[sid].get("deleted"):
        raise HTTPException(404, f"未知技能: {sid}")
    if not cat:
        raise HTTPException(400, "cat 必填")
    reg[sid]["cat"] = cat
    skills_mod.save_skills(DATA_BASE, reg)
    cats = skills_mod.load_user_cats(DATA_BASE)
    if cat not in skills_mod.CAT_ORDER and cat not in cats:
        cats.append(cat)
        skills_mod.save_user_cats(DATA_BASE, cats)
    return {"ok": True, "skill": reg[sid]}


@app.post("/api/skills/delete")
def delete_skill(body: dict):
    """删除技能。种子技能写墓碑,防止下次启动被种子合并复活。"""
    sid = str(body.get("skill") or "").strip()
    reg = skills_mod.load_skills(DATA_BASE)
    if sid not in reg:
        raise HTTPException(404, f"未知技能: {sid}")
    reg[sid] = {"id": sid, "deleted": True}
    skills_mod.save_skills(DATA_BASE, reg)
    return {"ok": True}


@app.get("/api/templates")
def list_templates():
    tpl_dir = paths_mod.DEFAULT_TEMPLATES
    out = []
    for f in sorted(os.listdir(tpl_dir)):
        if f.endswith(".yaml"):
            with open(os.path.join(tpl_dir, f), encoding="utf-8") as fh:
                meta = yaml.safe_load(fh) or {}
            out.append({"name": meta.get("name", f[:-5]), "title": meta.get("title", ""),
                        "steps": len(meta.get("steps", []))})
    return {"templates": out}


# fork 类事件: 监测面板聚合的对象(每次"选路"判断都算一个 fork)
_FORK_EVENT_TYPES = ("jev.note", "skill.activated", "skill.injected", "step.retry",
                     "step.escalated", "step.risk_gate", "flow.picked", "flow.derived")


def build_monitor(data_base: str) -> dict:
    """只读聚合: 给本地 agent 的监测接口——当前状态 + fork 决策统计。

    数据来源只有事件流(最近 10 场 run),零缓存零内部状态。
    """
    base = os.path.join(data_base, "runs")
    runs, forks_recent = [], []
    fork_total = 0
    fork_by_type: dict[str, int] = {}
    current = None
    if os.path.isdir(base):
        for name in sorted(os.listdir(base), reverse=True)[:10]:
            rd = os.path.join(base, name)
            state_path = os.path.join(rd, "state.json")
            if not os.path.exists(state_path):
                continue
            try:
                with open(state_path, encoding="utf-8") as fh:
                    st = json.load(fh)
            except Exception:  # noqa: BLE001 — 单个 run 损坏不挡聚合
                continue
            runs.append({"run_id": name, "status": st.get("status"),
                         "template": st.get("template"), "tier": st.get("tier")})
            if st.get("status") == "running" and current is None:
                current = {"run_id": name, "template": st.get("template"),
                           "tier": st.get("tier"),
                           "steps_done": sorted((st.get("outputs") or {}).keys())}
            ev_path = os.path.join(rd, "events.jsonl")
            if os.path.exists(ev_path):
                with open(ev_path, encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            e = json.loads(line)
                        except Exception:  # noqa: BLE001
                            continue
                        if e.get("type") in _FORK_EVENT_TYPES:
                            fork_total += 1
                            fork_by_type[e["type"]] = fork_by_type.get(e["type"], 0) + 1
                            forks_recent.append(e)
    forks_recent.sort(key=lambda e: e.get("ts", 0))
    skills_reg = skills_mod.load_skills(data_base)
    return {
        "runs": runs,
        "current": current,
        "forks": {"total": fork_total, "by_type": fork_by_type,
                  "recent": forks_recent[-5:]},
        "skills": {"total": len(skills_reg),
                   "packs": sum(1 for s in skills_reg.values() if s.get("mode") == "pack")},
    }


@app.get("/api/monitor")
def monitor():
    return build_monitor(DATA_BASE)


@app.get("/api/events/{run_id}")
def sse_events(run_id: str):
    evq: "queue.Queue[dict]" = queue.Queue(maxsize=500)

    def forward(evt: dict) -> None:
        if evt.get("run_id") != run_id:
            return
        try:
            evq.put_nowait(evt)
        except queue.Full:
            pass

    def gen():
        unsubscribe = events.subscribe(forward, base=DATA_BASE)
        seen = set()
        try:
            for evt in events.replay(DATA_BASE, run_id):
                seen.add((evt.get("seq"), evt.get("ts"), evt.get("type")))
                yield {"event": evt["type"], "data": json.dumps(evt, ensure_ascii=False)}
            yield {"event": "live", "data": "{}"}
            while True:
                try:
                    evt = evq.get(timeout=15)
                except queue.Empty:
                    yield {"event": "ping", "data": "{}"}
                    continue
                identity = (evt.get("seq"), evt.get("ts"), evt.get("type"))
                if identity in seen:
                    continue
                seen.add(identity)
                yield {"event": evt["type"], "data": json.dumps(evt, ensure_ascii=False)}
        finally:
            unsubscribe()

    return EventSourceResponse(gen())


@app.get("/api/events/{run_id}/all")
def all_events(run_id: str):
    """全量事件一次拉取(SSE 不可用时的轮询兜底)。"""
    return {"events": events.replay(DATA_BASE, run_id)}


@app.post("/api/session")
def create_session(body: dict):
    requirement = str(body.get("requirement") or "").strip()
    if not requirement:
        raise HTTPException(400, "requirement 必填")
    sid = session_mod.create(DATA_BASE, requirement)
    session_mod.kick(DATA_BASE, runner().router, skills_mod.load_skills(DATA_BASE), sid)
    return {"session_id": sid, "events": f"/api/session/{sid}/events"}


@app.get("/api/sessions")
def list_sessions():
    base = os.path.join(DATA_BASE, "sessions")
    out = []
    if os.path.isdir(base):
        for name in sorted(os.listdir(base), reverse=True):
            if not name.endswith(".json"):
                continue
            try:
                s = json.load(open(os.path.join(base, name), encoding="utf-8"))
                out.append({"id": s["id"], "title": s.get("title", ""),
                            "status": s.get("status", "idle"),
                            "injected": s.get("injected", []),
                            "turns": len(s.get("messages", []))})
            except Exception:  # noqa: BLE001
                continue
    return {"sessions": out[:30]}


@app.get("/api/session/{sid}")
def get_session(sid: str):
    try:
        return session_mod.load(DATA_BASE, sid)
    except FileNotFoundError as exc:
        raise HTTPException(404, "session 不存在") from exc


@app.post("/api/session/{sid}/message")
def session_message(sid: str, body: dict):
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "text 必填")
    if session_mod.busy(DATA_BASE, sid):
        raise HTTPException(409, "SOL 正在思考,稍候")
    session_mod.post_message(DATA_BASE, sid, text)
    session_mod.kick(DATA_BASE, runner().router, skills_mod.load_skills(DATA_BASE), sid)
    return {"ok": True}


@app.post("/api/session/{sid}/inject")
def session_inject(sid: str, body: dict):
    skill_id = str(body.get("skill") or "").strip()
    reg = skills_mod.load_skills(DATA_BASE)
    if skill_id not in reg:
        raise HTTPException(400, f"未知 skill: {skill_id}")
    evt = session_mod.inject(DATA_BASE, sid, skill_id, reg[skill_id].get("name", skill_id))
    if not session_mod.busy(DATA_BASE, sid):
        session_mod.kick(DATA_BASE, runner().router, reg, sid)
    return {"ok": True, "event": evt}


@app.get("/api/session/{sid}/events")
def session_events(sid: str):
    rid = f"sess-{sid}"
    evq: "queue.Queue[dict]" = queue.Queue(maxsize=500)

    def forward(evt: dict) -> None:
        if evt.get("run_id") != rid:
            return
        try:
            evq.put_nowait(evt)
        except queue.Full:
            pass

    def gen():
        unsubscribe = events.subscribe(forward, base=DATA_BASE)
        try:
            for evt in events.replay(DATA_BASE, rid):
                yield {"event": evt["type"], "data": json.dumps(evt, ensure_ascii=False)}
            yield {"event": "live", "data": "{}"}
            while True:
                try:
                    evt = evq.get(timeout=15)
                except queue.Empty:
                    yield {"event": "ping", "data": "{}"}
                    continue
                yield {"event": evt["type"], "data": json.dumps(evt, ensure_ascii=False)}
        finally:
            unsubscribe()

    return EventSourceResponse(gen())


# ── 会话回退(hermes 软删模式): 新增端点, 不动上方既有 session 端点 ──

@app.get("/api/sessions/{sid}")
def get_session_view(sid: str, all: bool = False):
    """会话详情: 缺省只回 active 消息(回退后的有效对话); ?all=1 全量含
    inactive(带 active:false 标记, 供审计查看被回退掉的历史)。"""
    try:
        sess = session_mod.load(DATA_BASE, sid)
    except FileNotFoundError as exc:
        raise HTTPException(404, "session 不存在") from exc
    if not all:  # 有效视图: 软删消息不出场
        sess = dict(sess)
        sess["messages"] = [m for m in sess.get("messages", []) if m.get("active", True)]
    return sess


@app.post("/api/sessions/{sid}/rewind")
def session_rewind(sid: str, body: dict):
    """按用户轮序号回退: 目标轮及其后消息全部软删(active=False, 原文保留),
    返回 {"rewound_to_uid", "deactivated", "rewind_count"}。"""
    turn = body.get("turn")
    if not isinstance(turn, int) or isinstance(turn, bool):
        raise HTTPException(400, "turn 必填(整数)")
    if session_mod.busy(DATA_BASE, sid):
        raise HTTPException(409, "SOL 正在思考,稍候")
    expect = body.get("expect_last_user_text")
    try:
        return session_mod.rewind(
            DATA_BASE, sid, turn,
            expect_last_user_text=(str(expect) if expect is not None else None))
    except FileNotFoundError as exc:
        raise HTTPException(404, "session 不存在") from exc
    except RuntimeError as exc:  # history changed / pin 校验失败
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:  # turn 越界
        raise HTTPException(400, str(exc)) from exc


# ── 免费模型雷达(启用引导第三步): OpenRouter $0 目录 + opencode zen 免费档 + 本机对照 ──
_FREE_CACHE = {"t": 0.0, "data": None}


def filter_free_openrouter(payload: list) -> list:
    """纯函数(供测试): 从 OpenRouter /models 里挑出输入输出全 $0 的文本模型。"""
    out = []
    for m in payload or []:
        pr = m.get("pricing") or {}
        try:
            free = float(pr.get("prompt") or 1) == 0 and float(pr.get("completion") or 1) == 0
        except (TypeError, ValueError):
            free = False
        if free and "image" not in (m.get("architecture") or {}).get("modality", ""):
            out.append({"id": m.get("id"), "name": m.get("name"),
                        "ctx": m.get("context_length"), "source": "openrouter"})
    return out


def _opencode_exe() -> str:
    for p in router_mod.load_providers(CONFIG_PATH).values():
        if p.kind == "cli" and "opencode" in (p.cmd or ""):
            return p.cmd.split(" run ")[0]
    return ""


@app.get("/api/models/free")
def free_models():
    """雷达: 三路并查——OpenRouter 公开目录($0) / opencode zen 免费档 / 本机已接入的免费位。"""
    import urllib.request as _u  # 雷达自己的客户端(函数内 import, 不污染模块名)
    now = time.time()
    if _FREE_CACHE["data"] and now - _FREE_CACHE["t"] < 600:
        return _FREE_CACHE["data"]
    sources, notes = [], []
    # ① OpenRouter 公开目录(列目录不需要 key; 推理时免费档仍需免费注册的 key)
    try:
        req = _u.Request("https://openrouter.ai/api/v1/models")
        with _u.urlopen(req, timeout=15) as r:
            payload = json.loads(r.read().decode()).get("data") or []
        free = filter_free_openrouter(payload)
        sources.append({"source": "openrouter", "note": "免费档仍需注册 key(充 $0 亦可), 走 openrouter.ai/api/v1",
                        "models": free[:40]})
    except Exception as exc:  # noqa: BLE001 — 雷达单路故障不挡整体
        notes.append(f"openrouter 扫描失败: {exc}")
    # ② opencode zen 免费档(本机 CLI, 免 key)
    exe = _opencode_exe()
    if exe and os.path.exists(exe.replace("/", os.sep)):
        try:
            r = subprocess.run([exe, "models"], capture_output=True, text=True, timeout=30)
            models = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
            sources.append({"source": "opencode", "note": "本机 CLI 免 key(实测 ling-3.1-flash-free rc=0)",
                            "models": [{"id": m, "name": m, "ctx": None, "source": "opencode"}
                                       for m in models if "free" in m or "big-pickle" in m][:40]})
        except Exception as exc:  # noqa: BLE001
            notes.append(f"opencode 扫描失败: {exc}")
    else:
        notes.append("opencode 二进制未找到")
    # ③ 本机已接入的免费位(供对照, 避免重复接入)
    configured = []
    for name, p in router_mod.load_providers(CONFIG_PATH).items():
        if (p.price_in or 0) == 0 and p.usable:
            configured.append({"name": name, "model": p.model, "tier": p.tier, "kind": p.kind})
    out = {"sources": sources, "notes": notes, "configured_free": configured,
           "hint": "接入 OpenRouter 免费档仍需其 key; opencode 免费档本机即用(CLI 只承担 worker)"}
    _FREE_CACHE["data"] = out
    _FREE_CACHE["t"] = now
    return out


@app.post("/api/providers/adopt")
def adopt_provider(body: dict):
    """雷达一键接入: 合并单条进 providers.json 覆盖层(不动 config.yaml)。"""
    name = str(body.get("name") or "").strip()
    if not name or not body.get("base_url"):
        raise HTTPException(status_code=400, detail="name 与 base_url 必填")
    overlay = os.path.join(DATA_BASE, "providers.json")
    old: dict = {}
    if os.path.exists(overlay):
        try:
            old = json.load(open(overlay, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            old = {}
    old[name] = {"base_url": body["base_url"], "model": body.get("model", ""),
                 "role": body.get("role", "worker"),
                 "tier": str(body.get("tier") or "light"),
                 "api": str(body.get("api") or "openai"),
                 "price_in": float(body.get("price_in") or 0.0),
                 "price_out": float(body.get("price_out") or 0.0),
                 "price_cache": float(body.get("price_cache") or 0.0),
                 "effort": "", "api_key": str(body.get("api_key") or "")}
    with open(overlay, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(old, fh, ensure_ascii=False, indent=1)
    return {"ok": True, "name": name}


# ── 供应商聚合视图(2026-10 用户纠偏: 通道≠供应商) ──────────────────
# glm-flash/glm-deep 是通道(路由条目), 智谱才是供应商。本层按 base_url 域名
# 把通道归组成供应商, 名称优先预设目录名; key/删除按供应商级作用于旗下全部通道。
def _host_of(u: str) -> str:
    from urllib.parse import urlparse
    try:
        host = urlparse(u).hostname or u
        return host[4:] if host.startswith("www.") else host
    except Exception:  # noqa: BLE001
        return u


def _preset_host_names() -> dict:
    try:
        return {_host_of(x["base_url"]): x for x in provider_presets()["presets"]}
    except Exception:  # noqa: BLE001
        return {}


@app.get("/api/vendors")
def list_vendors():
    """供应商聚合: 行=一家(base_url 域名归组), 旗下 models=[通道×模型]。"""
    provs = router_mod.load_providers(CONFIG_PATH)
    presets = _preset_host_names()
    groups: dict = {}
    for name, p in provs.items():
        if p.kind == "cli":  # CLI 执行器(opencode)不是 API 供应商
            continue
        host = _host_of(p.base_url)
        preset = presets.get(host) or {}
        g = groups.setdefault(host, {
            "name": str(preset.get("name") or host),
            "base_url": p.base_url, "host": host, "has_key": False, "usable": False, "no_key_required": False,
            "key_env": str(preset.get("key_env") or ""), "models": [], "_chan": set()})
        g["has_key"] = g["has_key"] or bool(p.api_key)
        g["usable"] = g["usable"] or p.usable
        g["no_key_required"] = g["no_key_required"] or (p.api == "kilo" and p.usable)
        g["models"].append({"chan": name, "model": p.model or name, "tier": p.tier,
                            "price_in": p.price_in, "price_out": p.price_out})
        g["_chan"].add(name.split("·")[0] if "·" in name else name)
    # 供应商名优先级: 预设目录名 > 通道名公共前缀(用户起的'供应商·模型'名) > 域名
    out = []
    for g in groups.values():
        if not presets.get(g["host"]):
            prefixes = {c for c in g["_chan"]}
            if len(prefixes) == 1 and next(iter(prefixes)) != "":
                cand = next(iter(prefixes))
                if cand and (len(g["models"]) > 1 or g["models"][0]["chan"].count("·")):
                    g["name"] = cand
        g.pop("_chan", None)
        out.append(g)
    return {"vendors": sorted(out, key=lambda g: (-len(g["models"]), g["name"]))}


@app.post("/api/vendors/key")
def vendor_save_key(body: dict):
    """供应商级存 key: 同 base_url 域名的全部通道一次写 key。"""
    host = _host_of(str(body.get("base_url") or ""))
    key = str(body.get("api_key") or "").strip()
    if not host or not key:
        raise HTTPException(400, "base_url 与 api_key 必填")
    provs = router_mod.load_providers(CONFIG_PATH)
    out = []
    hit = 0
    for name, p in provs.items():
        if _host_of(p.base_url) == host:
            out.append({"name": name, "base_url": p.base_url, "model": p.model,
                        "role": p.role, "tier": p.tier, "api": p.api,
                        "price_in": p.price_in, "price_out": p.price_out,
                        "price_cache": p.price_cache, "effort": p.effort, "api_key": key})
            hit += 1
        else:
            out.append({"name": name, "base_url": p.base_url, "model": p.model,
                        "role": p.role, "tier": p.tier, "api": p.api,
                        "price_in": p.price_in, "price_out": p.price_out,
                        "price_cache": p.price_cache, "effort": p.effort, "api_key": ""})
    if hit == 0:
        raise HTTPException(404, f"没有 base_url 属于 {host} 的通道")
    save_providers({"providers": out})
    return {"ok": True, "updated": hit}


@app.post("/api/vendors/delete")
def vendor_delete(body: dict):
    """供应商级删除: 同域名全部通道写墓碑。"""
    host = _host_of(str(body.get("base_url") or ""))
    if not host:
        raise HTTPException(400, "base_url 必填")
    provs = router_mod.load_providers(CONFIG_PATH)
    keep = [{"name": n, "base_url": p.base_url, "model": p.model,
             "role": p.role, "tier": p.tier, "api": p.api,
             "price_in": p.price_in, "price_out": p.price_out,
             "price_cache": p.price_cache, "effort": p.effort, "api_key": ""}
            for n, p in provs.items() if _host_of(p.base_url) != host]
    save_providers({"providers": keep})
    return {"ok": True}


@app.get("/api/providers")
def get_providers():
    out = []
    for name, p in router_mod.load_providers(CONFIG_PATH).items():
        out.append({"name": name, "base_url": p.base_url, "model": p.model,
                    "role": p.role, "tier": p.tier, "api": p.api, "kind": p.kind, "has_key": bool(p.api_key),
                    "price_in": p.price_in, "price_out": p.price_out,
                    "price_cache": p.price_cache, "effort": p.effort, "api_key": ""})
    return {"providers": out}


# ── 档位指派(独立于通道): light/mid/heavy/ultra 四槽各指派一个模型 ──
def _tiers_path() -> str:
    return os.path.join(DATA_BASE, "tiers.json")


def _load_tiers() -> dict:
    try:
        return json.load(open(_tiers_path(), encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


# catalog 探测缓存(2026-10: 33 通道串行探测 26s → 并行 + 缓存 10min, 档位页秒开)
_CATALOG_CACHE = {"t": 0.0, "data": None}


def _probe_chan_safe(spec: dict) -> list:
    """单通道探测, 失败按空处理(catalog 并行单元, 默认模型由调用方补)。"""
    try:
        return router_mod.probe_models(spec.get("base_url", ""), spec.get("api_key", ""),
                                       api=spec.get("api") or "openai")
    except Exception:  # noqa: BLE001
        return []


@app.get("/api/tiers/catalog")
def tiers_catalog():
    """全局模型清单(供选择对话框): 所有已配置通道名下探测到的模型(不分档总表)。

    每项: {provider(通道), model, tier, price_in, price_out, summary}。
    通道探测并行(最慢通道决定耗时), 结果缓存 10 分钟。
    """
    import concurrent.futures as _cf
    from .profiles import tier_for_model
    keyless = [{"provider": name, "model": p.model, "tier": p.tier,
                "price_in": p.price_in, "price_out": p.price_out,
                "summary": "Kilo 免费目录接入 · 调用尚未测试"}
               for name, p in router_mod.load_providers(CONFIG_PATH).items()
               if p.api == "kilo" and p.usable]
    if _CATALOG_CACHE["data"] is not None and time.time() - _CATALOG_CACHE["t"] < 600:
        cached = [m for m in _CATALOG_CACHE["data"]["models"] if m["provider"] not in {p["provider"] for p in keyless}]
        return {"models": cached + keyless}
    kb: dict = {}
    try:
        kb = json.load(open(os.path.join(DATA_BASE, "models.json"), encoding="utf-8")).get("models", {})
    except Exception:  # noqa: BLE001
        kb = {}
    out = []
    overlay = os.path.join(DATA_BASE, "providers.json")
    if os.path.exists(overlay):
        try:
            ov = json.load(open(overlay, encoding="utf-8")) or {}
            live = {c: sp for c, sp in ov.items()
                    if not sp.get("deleted") and sp.get("api_key")}
            with _cf.ThreadPoolExecutor(max_workers=8) as pool:
                futures = {c: pool.submit(_probe_chan_safe, sp) for c, sp in live.items()}
                for chan, fut in futures.items():
                    spec = live[chan]
                    models = fut.result()
                    if not models:
                        model = str(spec.get("model") or "").strip() or chan
                        info = kb.get(model) or {}
                        out.append({"provider": chan, "model": model,
                                    "tier": tier_for_model(model),
                                    "price_in": spec.get("price_in") or info.get("price_in") or 0,
                                    "price_out": spec.get("price_out") or info.get("price_out") or 0,
                                    "summary": info.get("summary") or ""})
                        continue
                    for m in models:
                        info = kb.get(m["id"]) or {}
                        out.append({"provider": chan, "model": m["id"],
                                    "tier": tier_for_model(m["id"], m.get("family", "")),
                                    "price_in": m.get("price_in") or info.get("price_in") or 0,
                                    "price_out": m.get("price_out") or info.get("price_out") or 0,
                                    "summary": info.get("summary") or ""})
        except Exception:  # noqa: BLE001
            pass
    _CATALOG_CACHE["data"] = {"models": out}
    _CATALOG_CACHE["t"] = time.time()
    return {"models": out + keyless}


@app.get("/api/tiers/available")
def tiers_available():
    """档位页: 已配置通道名下探测到的模型, 按档分组(LIGHT/MID/HEAVY/ULTRA)。

    每个通道探测其 /models(缓存), 按 tier_for_model 分档; 没探测过的通道
    只出默认模型一行(档按 tier_for_model 定)。各档列出该档的模型供勾选。
    """
    from .profiles import tier_for_model
    kb: dict = {}
    try:
        kb = json.load(open(os.path.join(DATA_BASE, "models.json"), encoding="utf-8")).get("models", {})
    except Exception:  # noqa: BLE001
        kb = {}
    out = {"light": [], "mid": [], "heavy": [], "ultra": []}
    overlay = os.path.join(DATA_BASE, "providers.json")
    if os.path.exists(overlay):
        try:
            ov = json.load(open(overlay, encoding="utf-8")) or {}
            for chan, spec in ov.items():
                if spec.get("deleted") or not spec.get("api_key"):
                    continue
                base = spec.get("base_url", "")
                key = spec.get("api_key", "")
                # 探测(缓存 10min): 每通道 /models
                try:
                    models = router_mod.probe_models(base, key, api=spec.get("api") or "openai")
                except Exception:  # noqa: BLE001 — 探测失败的通道只出默认模型
                    models = []
                if not models:
                    model = str(spec.get("model") or "").strip() or chan
                    info = kb.get(model) or {}
                    tier = spec.get("tier") or tier_for_model(model)
                    out.setdefault(tier, []).append({
                        "name": chan, "model": model, "base_url": base, "tier": tier,
                        "price_in": spec.get("price_in") or info.get("price_in") or 0,
                        "price_out": spec.get("price_out") or info.get("price_out") or 0,
                        "summary": info.get("summary") or "",
                        "strengths": info.get("strengths") or [],
                    })
                    continue
                for m in models:
                    info = kb.get(m["id"]) or {}
                    tier = tier_for_model(m["id"], m.get("family", ""))
                    out.setdefault(tier, []).append({
                        "name": chan, "model": m["id"], "base_url": base, "tier": tier,
                        "price_in": m.get("price_in") or info.get("price_in") or 0,
                        "price_out": m.get("price_out") or info.get("price_out") or 0,
                        "summary": info.get("summary") or "",
                        "strengths": info.get("strengths") or [],
                    })
        except Exception:  # noqa: BLE001
            pass
    return out


@app.get("/api/tiers/available-legacy")
def tiers_available_legacy():
    """档位页勾选用: 所有已配置供应商名下可用的模型(通道名→可勾模型清单)。

    来源: 覆盖层 providers.json 里未删的通道(has_key) + 该通道探测/目录出的模型;
    供档位页"已配置模型"动态表和四档多选池。
    """
    out = []
    # 知识库兜底: 覆盖层没写 model/价 时从 models.json 补(官方定位+全网价目)
    kb: dict = {}
    try:
        kb = json.load(open(os.path.join(DATA_BASE, "models.json"), encoding="utf-8")).get("models", {})
    except Exception:  # noqa: BLE001
        kb = {}
    overlay = os.path.join(DATA_BASE, "providers.json")
    if os.path.exists(overlay):
        try:
            ov = json.load(open(overlay, encoding="utf-8")) or {}
            for name, spec in ov.items():
                if spec.get("deleted") or not spec.get("api_key"):
                    continue
                model = str(spec.get("model") or "").strip()
                if not model:
                    # 覆盖层没写 model: 按通道名从知识库找默认模型
                    hit = next((k for k in kb if k.startswith(name.split("·")[0]) or name in k), None)
                    model = hit or name
                info = kb.get(model) or {}
                out.append({
                    "name": name, "model": model,
                    "base_url": spec.get("base_url", ""),
                    "tier": spec.get("tier", "mid"),
                    "price_in": spec.get("price_in") or info.get("price_in") or 0,
                    "price_out": spec.get("price_out") or info.get("price_out") or 0,
                    "strengths": info.get("strengths") or [],
                    "summary": info.get("summary") or "",
                })
        except Exception:  # noqa: BLE001
            pass
    return {"models": out}


@app.get("/api/tiers")
def get_tiers():
    """四档指派(多选池): {light: ["glm-flash","luna"], mid: ["kimi"], heavy: ["glm-deep"], ultra: []}。
    旧 data/tiers.json 单选字符串自动归一化为单元素列表。"""
    raw = _load_tiers()
    tiers = {t: ([raw[t]] if isinstance(raw.get(t), str) and raw[t] else list(raw.get(t) or []))
             for t in ("light", "mid", "heavy", "ultra")}
    return {"tiers": tiers}


@app.post("/api/tiers")
def save_tiers(body: dict):
    """保存四档指派(多选池): 每档是通道名列表。旧版单选字符串也兼容(转成单元素列表)。"""
    def _as_list(v) -> list:
        if isinstance(v, list):
            return [str(x) for x in v if str(x).strip()]
        if isinstance(v, str) and v.strip():
            return [v.strip()]
        return []
    tiers = {t: _as_list(body.get(t)) for t in ("light", "mid", "heavy", "ultra")}
    with open(_tiers_path(), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(tiers, fh, ensure_ascii=False, indent=1)
    return {"ok": True, "tiers": tiers}


@app.get("/api/models/learned")
def learned_models():
    """模型知识缓存(设置页学一下后落盘): 名称 → 描述/擅长/参考价。"""
    p = os.path.join(DATA_BASE, "models.json")
    if not os.path.exists(p):
        return {"models": {}}
    try:
        return {"models": json.load(open(p, encoding="utf-8")) or {}}
    except Exception:  # noqa: BLE001
        return {"models": {}}


@app.post("/api/models/learn")
def learn_models(body: dict):
    """落盘模型知识(描述/擅长/参考价): {models: {name: {desc, strengths, price_in, price_out}}}。"""
    p = os.path.join(DATA_BASE, "models.json")
    old: dict = {}
    if os.path.exists(p):
        try:
            old = json.load(open(p, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            old = {}
    for name, info in (body.get("models") or {}).items():
        old[name] = {k: info.get(k) for k in ("desc", "strengths", "price_in", "price_out", "ctx")
                     if info.get(k) is not None}
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(old, fh, ensure_ascii=False, indent=1)
    return {"ok": True, "learned": len(body.get("models") or {})}


@app.post("/api/providers/probe-build")
def probe_build(body: dict):
    """key 一键建档: 探测该家 /models → 按擅长分档 → 全量写进 providers.json 覆盖层。

    主体: {name(厂商通道名), base_url, api_key, api, tier_hint}
    返回: {created: [...], skipped_existing: [...], tiers: {light:[], mid:[], heavy:[]}}
    """
    from .profiles import dedupe_by_family, tier_for_model
    name = str(body.get("name") or "").strip()
    base_url = str(body.get("base_url") or "").strip()
    api_key = str(body.get("api_key") or "").strip()
    if not name or not base_url:
        raise HTTPException(400, "name 与 base_url 必填")
    try:
        raw = router_mod.probe_models(base_url, api_key, api=str(body.get("api") or "openai"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"探测失败: {exc}") from exc
    models, skipped_family = dedupe_by_family(raw)  # 同家族只留当打的(4.6/4.7/5.1/5.2 这类过渡代不建档)
    overlay = os.path.join(DATA_BASE, "providers.json")
    old: dict = {}
    if os.path.exists(overlay):
        try:
            old = json.load(open(overlay, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            old = {}
    created, skipped, tiers = [], [], {"light": [], "mid": [], "heavy": []}
    for m in models:
        mid = m["id"]
        if mid in old and old[mid].get("api_key"):
            skipped.append(mid)
            continue
        tier = str(body.get("tier_hint") or "").strip() or tier_for_model(mid, m.get("family", ""))
        chan = f"{name}·{mid.split('/')[-1][:22]}"
        old[chan] = {"base_url": base_url, "model": mid, "role": "worker", "tier": tier,
                     "api": str(body.get("api") or "openai"),
                     "price_in": float(m.get("price_in") or 0.0),
                     "price_out": float(m.get("price_out") or 0.0),
                     "price_cache": float(m.get("price_cache") or 0.0),
                     "effort": "", "api_key": api_key}
        created.append(chan)
        tiers.setdefault(tier, []).append(mid)
    with open(overlay, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(old, fh, ensure_ascii=False, indent=1)
    return {"ok": True, "created": created, "skipped_existing": skipped,
            "skipped_family": skipped_family, "tiers": tiers}


@app.post("/api/providers/probe")
def probe_provider(body: dict):
    """用 base_url+key ping 官网 /models, 返回模型列表(附擅长/参考价知识表)。

    本地 llama.cpp/ollama/vLLM 同一入口(key 随意填 local)。
    """
    base_url = str(body.get("base_url") or "").strip()
    if not base_url:
        raise HTTPException(400, "base_url 必填")
    # key 解析: 行内填了用行内的; 没填按 name 用服务端存的生效 key(key 永不下发前端,
    # 所以前端探测有 key 的老通道必然带空 key——这里必须兜)
    api_key = str(body.get("api_key") or "").strip()
    if not api_key and body.get("name"):
        api_key = str((router_mod.load_providers(CONFIG_PATH).get(str(body["name"])) or _Empty()).api_key or "")
    try:
        models = router_mod.probe_models(base_url, api_key,
                                         api=str(body.get("api") or "openai"))
    except Exception as exc:  # noqa: BLE001 — 探测失败给可读错误
        raise HTTPException(502, f"探测失败: {exc}") from exc
    return {"models": models}


def _jev_key_path() -> str:
    return os.path.join(DATA_BASE, "jev.json")


def _load_jev_key() -> str:
    try:
        with open(_jev_key_path(), encoding="utf-8") as fh:
            return str((json.load(fh) or {}).get("api_key") or "")
    except Exception:  # noqa: BLE001
        return ""


@app.get("/api/jevkey")
def get_jev_key():
    """决策模型配置(不回 key): mode=systemone|local + 本地端点信息。"""
    cfg: dict = {}
    try:
        with open(_jev_key_path(), encoding="utf-8") as fh:
            cfg = json.load(fh) or {}
    except Exception:  # noqa: BLE001
        cfg = {}
    has = bool(cfg.get("api_key") or os.environ.get("JEVMODEL_API_KEY")
               or os.environ.get("JEV_API_KEY")
               or os.environ.get("OPENROUTER_API_KEY"))
    if str(cfg.get("mode") or "") == "local" and cfg.get("base_url") and cfg.get("model"):
        has = True
    # 通道清单(决策模型下拉): 从已接入通道里选, base_url/model/key 全自动
    chans = [{"chan": n, "model": p.model or n, "base_url": p.base_url,
              "host": _host_of(p.base_url)}
             for n, p in router_mod.load_providers(CONFIG_PATH).items() if p.model]
    return {"has_key": has, "api_key": "", "mode": str(cfg.get("mode") or "systemone"),
            "base_url": str(cfg.get("base_url") or ""), "model": str(cfg.get("model") or ""),
            "chan": str(cfg.get("chan") or ""), "chans": chans}


@app.post("/api/jevkey")
def save_jev_key(body: dict):
    """决策模型配置双形态:
    - {"mode":"systemone", "api_key": ...}  jevmodel.org / OpenRouter key
    - {"mode":"local", "base_url":..., "model":..., "api_key"?: ...}
      llama.cpp/vLLM/Ollama 等 OpenAI 兼容端点(本地 key 随意填 local)
    字段留空=沿用旧值。
    """
    os.makedirs(DATA_BASE, exist_ok=True)
    old: dict = {}
    try:
        with open(_jev_key_path(), encoding="utf-8") as fh:
            old = json.load(fh) or {}
    except Exception:  # noqa: BLE001
        old = {}
    mode = str(body.get("mode") or old.get("mode") or "systemone")
    cfg = {"mode": mode,
           "api_key": str(body.get("api_key") or old.get("api_key") or ""),
           "base_url": str(body.get("base_url") or old.get("base_url") or ""),
           "model": str(body.get("model") or old.get("model") or ""),
           "chan": str(body.get("chan") or old.get("chan") or "")}
    # 通道引用: 选已接入的模型, 三件套自动展开(含该通道已配的 key)
    if mode == "local" and cfg["chan"]:
        hit = router_mod.load_providers(CONFIG_PATH).get(cfg["chan"])
        if not hit:
            raise HTTPException(404, "通道不存在: " + cfg["chan"])
        cfg["base_url"] = hit.base_url
        cfg["model"] = hit.model
        if hit.api_key:
            cfg["api_key"] = hit.api_key
    if mode == "local" and not (cfg["base_url"] and cfg["model"]):
        raise HTTPException(400, "local 模式需要选通道或填 base_url+model")
    with open(_jev_key_path(), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=1)
    return {"ok": True}


class _Empty:
    api_key = ""


@app.post("/api/providers")
def save_providers(body: dict):
    """设置页保存: 写 /data/providers.json 覆盖层(不动 config.yaml)。"""
    overlay = os.path.join(DATA_BASE, "providers.json")
    old: dict = {}
    if os.path.exists(overlay):
        try:
            old = json.load(open(overlay, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            old = {}
    merged: dict = {}
    for p in body.get("providers", []):
        name = str(p.get("name") or "").strip()
        if not name or not p.get("base_url"):
            continue
        # key 留空 = 沿用旧值; 旧覆盖层也没有时回落到当前生效值(env/config)——
        # 否则 UI 每次 SAVE 都会把环境变量 key 抹成空(实测踩坑: has_key 莫名变 False 的真凶)
        key = (str(p.get("api_key") or "").strip()
               or str((old.get(name) or {}).get("api_key") or "")
               or str((router_mod.load_providers(CONFIG_PATH).get(name) or _Empty()).api_key or ""))
        merged[name] = {"base_url": p["base_url"], "model": p.get("model", ""),
                        "role": p.get("role", "worker"),
                        "tier": str(p.get("tier") or "mid"),
                        "api": str(p.get("api") or "openai"),
                        "price_in": float(p.get("price_in") or 0.0),
                        "price_out": float(p.get("price_out") or 0.0),
                        "price_cache": float(p.get("price_cache") or 0.0),
                        "effort": str(p.get("effort") or "").strip().lower(),
                        "api_key": key}
    # 删除语义: 旧有(覆盖层或 config.yaml)而本次缺席的 → 写墓碑,
    # 否则 config.yaml 里的原条目会在下次 GET 时"复活"。
    for name in set(list(old) + list(router_mod.load_providers(CONFIG_PATH))):
        if name not in merged:
            merged[name] = {"deleted": True}
    with open(overlay, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(merged, fh, ensure_ascii=False, indent=1)
    return {"ok": True, "saved": len(merged)}


@app.post("/api/providers/test")
def test_provider(body: dict):
    spec = {"base_url": body.get("base_url", ""), "model": body.get("model", ""),
            "role": "worker", "api_key": body.get("api_key") or ""}
    prov = router_mod.Provider(name=body.get("name") or "test", base_url=spec["base_url"],
                               api_key=spec["api_key"], model=spec["model"])
    try:
        router_mod.Router({}).call(prov, "你是连通性测试。", "回复: OK", on_event=None)
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:120]}


# ── 智能体连接状态 ──────────────────────────────────────────────
# MCP/HTTP 客户端(zcode/codex/claude…)启动时注册并周期心跳;
# 超过 TTL 无心跳视为离线。注册表只在内存——服务重启后等客户端下一次心跳重建。
_AGENTS: dict = {}
AGENT_TTL_S = 90


def _live_agents() -> list:
    now = time.time()
    for name in [n for n, v in _AGENTS.items() if now - v["last_seen"] > AGENT_TTL_S]:
        _AGENTS.pop(name, None)
    return [{"name": n, "via": v.get("via", "mcp"), "online": True,
             "last_seen": round(v["last_seen"], 1)} for n, v in _AGENTS.items()]


@app.post("/api/agents/heartbeat")
def agents_heartbeat(body: dict):
    """MCP 客户端注册/心跳。name 必填(mcp_server 自动识别宿主); via=mcp|http。"""
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "name required")
    _AGENTS[name] = {"last_seen": time.time(), "via": str(body.get("via") or "mcp")}
    return {"ok": True, "agents": _live_agents()}


@app.get("/api/agents")
def agents_list():
    """当前在线的客户端名单(前端并上已知 roster 显示未连接态)。"""
    return {"agents": _live_agents(), "ttl": AGENT_TTL_S}


@app.get("/", response_class=HTMLResponse)
def index():
    """UI 入口: 优先 Next.js 静态导出(web/out), 回退内置单文件版。

    no-cache: index.html 本身不带 hash, 浏览器缓存它就会一直引用旧 chunk
    ——服务重启/前端更新后用户页面停在旧版, 表现为"新功能没反应"。
    """
    web_dist = os.path.join(os.path.dirname(__file__), "..", "web", "out", "index.html")
    if os.path.exists(web_dist):
        return HTMLResponse(open(web_dist, encoding="utf-8").read(),
                            headers={"Cache-Control": "no-cache"})
    legacy = os.path.join(os.path.dirname(__file__), "static", "index.legacy.html")
    return HTMLResponse(open(legacy, encoding="utf-8").read(),
                        headers={"Cache-Control": "no-cache"})
