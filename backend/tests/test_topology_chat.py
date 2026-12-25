"""对话式拓扑 AI、增量补丁应用与额度自动升额测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.services import ai_service, topology_patch


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def ai_config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "ai_config.json"
    monkeypatch.setenv("NETOPS_AI_CONFIG_PATH", str(path))
    monkeypatch.delenv("NETOPS_AI_API_KEY", raising=False)
    return path


def _create_topology(client, token: str, name: str) -> dict:
    resp = client.post(
        "/api/v1/topology",
        headers=_auth(token),
        json={"name": name, "category": "lan"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _add_node(client, token: str, topo_id: int, name: str, **extra) -> dict:
    payload = {"node_type": "device", "name": name, "device_type": "switch"}
    payload.update(extra)
    resp = client.post(
        f"/api/v1/topology/{topo_id}/nodes",
        headers=_auth(token),
        json=payload,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------- 补丁协议 ----------------

def test_normalize_patch_filters_illegal_operations() -> None:
    parsed = {
        "operations": [
            {"op": "add_node", "name": "汇聚交换机-01", "device_type": "switch", "layer": 4},
            {"op": "drop_database", "name": "危险操作"},
            {"op": "update_node"},
            {"op": "add_edge", "source": "A", "target": "A"},
            {"op": "set_config", "name": "核心交换机-01", "config_note": "配置 VLAN 10"},
        ]
    }
    operations, dropped = topology_patch.normalize_patch(parsed)
    ops = [item["op"] for item in operations]
    assert ops == ["add_node", "set_config"]
    assert len(dropped) == 3
    # update_node 只保留白名单字段
    updated = topology_patch.normalize_patch({
        "operations": [{"op": "update_node", "name": "核心交换机-01", "fields": {"layer": 3, "device_id": 9}}]
    })[0]
    assert updated[0]["fields"] == {"layer": 3}


def test_validate_patch_detects_missing_and_duplicate() -> None:
    errors, warnings = topology_patch.validate_patch(
        [
            {"op": "add_edge", "source": "核心交换机-01", "target": "不存在的设备"},
            {"op": "remove_node", "name": "不存在的节点"},
        ],
        {"核心交换机-01"},
        set(),
    )
    assert any("不存在" in message for message in errors)
    assert errors


# ---------------- 增量补丁草稿应用 ----------------

def test_patch_draft_applies_incrementally(client, admin_token: str) -> None:
    """补丁应用只改目标节点，保留既有节点与人工布局。"""
    topo = _create_topology(client, admin_token, "增量补丁测试")
    tid = topo["id"]
    try:
        _add_node(client, admin_token, tid, "核心交换机-01", layer=3, config_note="原始配置")
        _add_node(client, admin_token, tid, "接入交换机-01", layer=5)

        # 通过对话接口产出补丁草稿（mock 模型返回固定补丁）
        from app.services import topology_chat

        def fake_call(config, api_key, messages, **kwargs):
            return (
                '{"analysis":"建议补充汇聚层并完善配置","operations":['
                '{"op":"add_node","name":"汇聚交换机-01","device_type":"switch","layer":4,'
                '"config_note":"配置 VLAN 100 网关"},'
                '{"op":"set_config","name":"核心交换机-01","config_note":"核心配置已补全"}]}',
                None,
            )

        monkeypatched = pytest.MonkeyPatch()
        monkeypatched.setattr(ai_service, "call_model_with_retry", fake_call)
        monkeypatched.setattr(
            ai_service, "get_effective_config",
            lambda: {"enabled": True, "base_url": "http://x", "model": "test", "temperature": 0.2,
                     "max_tokens": 4096, "timeout_seconds": 30},
        )
        monkeypatched.setattr(ai_service, "get_api_key", lambda config: "key")
        try:
            resp = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "请补充汇聚层设备并完善核心配置"},
            )
            assert resp.status_code == 200, resp.text
            result = resp.json()
        finally:
            monkeypatched.undo()

        assert result["source"] == "ai"
        assert result["draft_id"] is not None
        assert len(result["operations"]) == 2

        draft = client.get(
            f"/api/v1/topology/{tid}/drafts/{result['draft_id']}",
            headers=_auth(admin_token),
        ).json()
        assert draft["mode"] == "patch"
        assert "汇聚交换机-01" in draft["diff"]["added_nodes"]
        assert "核心交换机-01" in draft["diff"]["modified_nodes"]
        assert draft["validation"]["valid"] is True

        # 应用前节点数不变
        before = client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(admin_token)).json()
        assert len(before) == 2

        apply_resp = client.post(
            f"/api/v1/topology/{tid}/drafts/{result['draft_id']}/apply",
            headers=_auth(admin_token),
            json={},
        )
        assert apply_resp.status_code == 200, apply_resp.text
        applied = apply_resp.json()
        assert applied["created_nodes"] == 1
        assert applied["auto_snapshot_version"] is not None

        after = client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(admin_token)).json()
        assert len(after) == 3
        names = {item["name"] for item in after}
        assert {"核心交换机-01", "接入交换机-01", "汇聚交换机-01"} <= names
        core = next(item for item in after if item["name"] == "核心交换机-01")
        assert core["config_note"] == "核心配置已补全"
        # 接入交换机未受影响
        access = next(item for item in after if item["name"] == "接入交换机-01")
        assert access["config_note"] is None
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


# ---------------- 对话闭环 ----------------

def test_chat_continues_session_and_persists_history(client, admin_token: str) -> None:
    """多轮对话：同一会话继续追问，历史消息持久化。"""
    topo = _create_topology(client, admin_token, "对话会话测试")
    tid = topo["id"]
    try:
        calls: list[list[dict[str, str]]] = []

        def fake_call(config, api_key, messages, **kwargs):
            calls.append(messages)
            return ('{"analysis":"第一轮分析","operations":[]}', None)

        mp = pytest.MonkeyPatch()
        mp.setattr(ai_service, "call_model_with_retry", fake_call)
        mp.setattr(
            ai_service, "get_effective_config",
            lambda: {"enabled": True, "base_url": "http://x", "model": "test", "temperature": 0.2,
                     "max_tokens": 4096, "timeout_seconds": 30},
        )
        mp.setattr(ai_service, "get_api_key", lambda config: "key")
        try:
            first = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "分析一下当前拓扑"},
            )
            assert first.status_code == 200, first.text
            first_body = first.json()
            session_id = first_body["session_id"]
            assert first_body["source"] == "ai"
            assert first_body["analysis"] == "第一轮分析"

            second = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "继续优化", "session_id": session_id},
            )
            assert second.status_code == 200, second.text
            second_body = second.json()
            assert second_body["session_id"] == session_id
            assert len(second_body["messages"]) == 4
        finally:
            mp.undo()

        # 第二轮请求应带上第一轮历史
        assert len(calls) == 2
        history_text = "\n".join(item["content"] for item in calls[1])
        assert "分析一下当前拓扑" in history_text
        assert "继续优化" in history_text

        # 历史消息可回读
        messages = client.get(
            f"/api/v1/topology/{tid}/ai/sessions/{session_id}/messages",
            headers=_auth(admin_token),
        ).json()
        assert len(messages) == 4
        assert messages[0]["role"] == "user"
        assert messages[1]["role"] == "assistant"
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_chat_falls_back_to_rule_when_model_unavailable(client, admin_token: str) -> None:
    """未启用大模型时仍返回本地分析，不中断对话链路。"""
    topo = _create_topology(client, admin_token, "规则降级对话")
    tid = topo["id"]
    try:
        mp = pytest.MonkeyPatch()
        mp.setattr(
            ai_service, "get_effective_config",
            lambda: {"enabled": False, "base_url": "", "model": "", "temperature": 0.2,
                     "max_tokens": 4096, "timeout_seconds": 30},
        )
        mp.setattr(ai_service, "get_api_key", lambda config: None)
        try:
            resp = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "看看这张图有什么问题"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
        finally:
            mp.undo()

        assert body["source"] == "rule"
        assert body["fallback_reason"]
        assert body["analysis"]
        assert body["draft_id"] is None
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


# ---------------- 额度自动升额 ----------------

def test_call_model_with_retry_escalates_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    """推理耗尽额度时自动提升 max_tokens 重试，而不是要求用户改设置。"""
    seen: list[int] = []

    def fake_call(config, api_key, messages):
        seen.append(int(config["max_tokens"]))
        if len(seen) < 3:
            from app.core.errors import AppError

            raise AppError(
                "AI_PROVIDER_ERROR",
                "大模型推理已耗尽输出额度，尚未生成正文；请在设置中调大 max_tokens 后重试",
                502,
            )
        return '{"ok":true}', None

    monkeypatch.setattr(ai_service, "call_model", fake_call)
    answer, _ = ai_service.call_model_with_retry(
        {"max_tokens": 4096}, "key", [{"role": "user", "content": "hi"}]
    )
    assert answer == '{"ok":true}'
    assert seen == [4096, 8192, 16384]


def test_call_model_with_retry_reraises_other_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.errors import AppError

    def fake_call(config, api_key, messages):
        raise AppError("AI_PROVIDER_ERROR", "无法连接大模型服务：超时", 502)

    monkeypatch.setattr(ai_service, "call_model", fake_call)
    with pytest.raises(AppError):
        ai_service.call_model_with_retry({"max_tokens": 4096}, "key", [])


# ---------------- revision 过期不应误报 ----------------

def _mock_ai(mp: pytest.MonkeyPatch, answer: str) -> None:
    mp.setattr(ai_service, "call_model_with_retry", lambda config, api_key, messages, **kw: (answer, None))
    mp.setattr(
        ai_service, "get_effective_config",
        lambda: {"enabled": True, "base_url": "http://x", "model": "test", "temperature": 0.2,
                 "max_tokens": 4096, "timeout_seconds": 30},
    )
    mp.setattr(ai_service, "get_api_key", lambda config: "key")


def test_chat_survives_stale_revision(client, admin_token: str) -> None:
    """画布上挪动节点导致 revision 变化后，AI 对话不应报「已被其他操作修改」。"""
    topo = _create_topology(client, admin_token, "revision 漂移对话")
    tid = topo["id"]
    try:
        node = _add_node(client, admin_token, tid, "核心交换机-01", layer=3)
        stale_revision = node["revision"] if "revision" in node else 1

        # 模拟用户随后在画布上拖动节点（写坐标会递增 revision）
        moved = client.put(
            f"/api/v1/topology/{tid}/nodes/{node['id']}",
            headers=_auth(admin_token),
            json={"pos_x": 120.0, "pos_y": 240.0},
        )
        assert moved.status_code == 200, moved.text
        current = client.get(f"/api/v1/topology/{tid}", headers=_auth(admin_token)).json()
        assert current["revision"] != stale_revision  # 基线确实已漂移

        mp = pytest.MonkeyPatch()
        _mock_ai(mp, '{"analysis":"当前拓扑可继续优化","operations":[]}')
        try:
            resp = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "继续分析", "expected_revision": stale_revision},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
        finally:
            mp.undo()

        assert body["source"] == "ai"
        assert body["stale_base"] is True
        assert body["revision"] == current["revision"]
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_ai_draft_survives_stale_revision(client, admin_token: str) -> None:
    """整体生成草稿是只读语义，revision 过期时仍应能生成预览。"""
    topo = _create_topology(client, admin_token, "revision 漂移生成")
    tid = topo["id"]
    try:
        node = _add_node(client, admin_token, tid, "核心交换机-01", layer=3)
        stale_revision = 1
        client.put(
            f"/api/v1/topology/{tid}/nodes/{node['id']}",
            headers=_auth(admin_token),
            json={"pos_x": 10.0, "pos_y": 20.0},
        )

        mp = pytest.MonkeyPatch()
        _mock_ai(mp, (
            '{"analysis":"生成演示拓扑","principle":"分层结构",'
            '"nodes":[{"key":"n1","name":"防火墙-01","device_type":"firewall","layer":2,"config_note":"划分安全域"}],'
            '"edges":[]}'
        ))
        try:
            resp = client.post(
                f"/api/v1/topology/{tid}/ai-draft",
                headers=_auth(admin_token),
                json={"description": "一台防火墙", "replace": True, "expected_revision": stale_revision},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
        finally:
            mp.undo()
        assert body["status"] == "pending"
        assert body["mode"] == "replace"
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_patch_draft_applies_despite_revision_drift(client, admin_token: str) -> None:
    """增量补丁只改动列出的对象，基线漂移后仍可安全应用。"""
    topo = _create_topology(client, admin_token, "补丁容忍漂移")
    tid = topo["id"]
    try:
        node = _add_node(client, admin_token, tid, "核心交换机-01", layer=3)
        mp = pytest.MonkeyPatch()
        _mock_ai(mp, (
            '{"analysis":"补充汇聚层","operations":['
            '{"op":"add_node","name":"汇聚交换机-01","device_type":"switch","layer":4,'
            '"config_note":"配置网关"}]}'
        ))
        try:
            resp = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "补充汇聚层"},
            )
            assert resp.status_code == 200, resp.text
            draft_id = resp.json()["draft_id"]
        finally:
            mp.undo()
        assert draft_id is not None

        # 生成草稿后，别的会话修改了拓扑（revision 漂移）
        client.put(
            f"/api/v1/topology/{tid}/nodes/{node['id']}",
            headers=_auth(admin_token),
            json={"pos_x": 300.0, "pos_y": 300.0},
        )

        apply_resp = client.post(
            f"/api/v1/topology/{tid}/drafts/{draft_id}/apply",
            headers=_auth(admin_token),
            json={},
        )
        assert apply_resp.status_code == 200, apply_resp.text
        names = {
            item["name"]
            for item in client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(admin_token)).json()
        }
        assert "汇聚交换机-01" in names
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_replace_draft_rejects_revision_drift(client, admin_token: str) -> None:
    """整体重绘会清空全部内容，必须拒绝在基线漂移后应用。"""
    topo = _create_topology(client, admin_token, "重绘拒绝漂移")
    tid = topo["id"]
    try:
        node = _add_node(client, admin_token, tid, "核心交换机-01", layer=3)
        mp = pytest.MonkeyPatch()
        _mock_ai(mp, (
            '{"analysis":"重绘","mode":"redraw","principle":"分层",'
            '"nodes":[{"key":"n1","name":"防火墙-01","device_type":"firewall","layer":2}],'
            '"edges":[]}'
        ))
        try:
            resp = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "重新画一张图"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
        finally:
            mp.undo()
        assert body["mode"] == "replace"
        assert body["draft_id"] is not None

        # 基线漂移后整体重绘必须被拒绝
        client.put(
            f"/api/v1/topology/{tid}/nodes/{node['id']}",
            headers=_auth(admin_token),
            json={"pos_x": 400.0, "pos_y": 400.0},
        )
        apply_resp = client.post(
            f"/api/v1/topology/{tid}/drafts/{body['draft_id']}/apply",
            headers=_auth(admin_token),
            json={},
        )
        assert apply_resp.status_code == 409, apply_resp.text
        assert apply_resp.json()["detail"]["code"] == "REVISION_CONFLICT"
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


# ---------------- 模型未按 JSON 返回时不误报 ----------------

def test_normalize_patch_absent_operations_is_not_an_error() -> None:
    """模型只做分析、省略 operations 时不应被当作不安全输出。"""
    assert topology_patch.normalize_patch({}) == ([], [])
    assert topology_patch.normalize_patch({"analysis": "只做分析"}) == ([], [])
    assert topology_patch.normalize_patch(None) == ([], [])
    # 兼容常见别名与单个操作对象
    ops, dropped = topology_patch.normalize_patch({
        "actions": [{"op": "add_node", "name": "汇聚交换机-01", "device_type": "switch"}],
    })
    assert len(ops) == 1 and dropped == []
    ops, dropped = topology_patch.normalize_patch({
        "operations": {"op": "set_config", "name": "核心交换机-01", "config_note": "配置 VLAN"},
    })
    assert len(ops) == 1 and dropped == []


def test_chat_accepts_plain_text_answer(client, admin_token: str) -> None:
    """模型返回纯文本时直接展示为分析回复，不丢弃正文、不报格式错误。"""
    topo = _create_topology(client, admin_token, "纯文本回答")
    tid = topo["id"]
    try:
        _add_node(client, admin_token, tid, "核心交换机-01", layer=3)
        mp = pytest.MonkeyPatch()
        _mock_ai(mp, "当前拓扑只有一台核心交换机，建议补充边界防火墙与汇聚层设备。")
        try:
            resp = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "分析一下当前拓扑"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
        finally:
            mp.undo()
        assert body["source"] == "ai"
        assert "建议补充边界防火墙" in body["analysis"]
        assert body["dropped"] == []
        assert body["operations"] == []
        assert body["errors"] == []
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_chat_accepts_json_without_operations(client, admin_token: str) -> None:
    """模型返回 JSON 但省略 operations 字段时，只做分析展示，不出现丢弃告警。"""
    topo = _create_topology(client, admin_token, "缺 operations 字段")
    tid = topo["id"]
    try:
        _add_node(client, admin_token, tid, "核心交换机-01", layer=3)
        mp = pytest.MonkeyPatch()
        _mock_ai(mp, '{"analysis":"结构基本合理，建议补充冗余与配置说明。"}')
        try:
            resp = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "评审一下"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
        finally:
            mp.undo()
        assert body["analysis"] == "结构基本合理，建议补充冗余与配置说明。"
        assert body["dropped"] == []
        assert body["draft_id"] is None
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


# ---------------- 输出被长度截断 ----------------

def test_call_model_with_retry_escalates_on_truncated_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """正文非空但 finish_reason=length（如重绘 JSON 被截断）时也要升额重试。"""
    import httpx

    seen_tokens: list[int] = []
    replies = [
        {"choices": [{"finish_reason": "length", "message": {"content": '{"analysis":"半截'}}]},
        {"choices": [{"finish_reason": "stop", "message": {"content": '{"analysis":"完整","nodes":[]}'}}]},
    ]

    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            seen_tokens.append(kwargs["json"]["max_tokens"])
            return FakeResponse(replies[len(seen_tokens) - 1])

    monkeypatch.setattr(httpx, "Client", FakeClient)
    answer, _ = ai_service.call_model_with_retry(
        {"base_url": "https://llm.example.com/v1", "model": "m",
         "temperature": 0.2, "max_tokens": 4096, "timeout_seconds": 10},
        "sk-test",
        [{"role": "user", "content": "hi"}],
    )
    assert answer == '{"analysis":"完整","nodes":[]}'
    assert seen_tokens == [4096, 8192]


def test_chat_truncated_json_shows_partial_analysis_not_raw_json(
    client, admin_token: str,
) -> None:
    """模型输出被截断时，不把半截 JSON 当正文展示，尽量摘出 analysis 并提示重试。"""
    topo = _create_topology(client, admin_token, "截断输出处理")
    tid = topo["id"]
    try:
        _add_node(client, admin_token, tid, "核心交换机-01", layer=3)
        truncated = (
            '{"analysis":"建议采用单臂路由并补齐 VLAN 网关配置。","mode":"redraw",'
            '"nodes":[{"key":"n1","name":"互联网","device_type":"network_cloud","layer":0,"config_note":"'
        )
        mp = pytest.MonkeyPatch()
        _mock_ai(mp, truncated)
        try:
            resp = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "重新画一张单臂路由拓扑"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
        finally:
            mp.undo()
        assert body["source"] == "ai"
        assert body["draft_id"] is None
        assert "建议采用单臂路由" in body["analysis"]
        assert "截断" in body["analysis"]
        assert '"nodes"' not in body["analysis"]
        assert "截断" in (body["fallback_reason"] or "")
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_ai_sessions_list_with_existing_session(client, admin_token: str) -> None:
    """已有 AI 会话时，会话列表接口应正常返回（曾因 ORM 校验缺 from_attributes 报 500）。"""
    topo = _create_topology(client, admin_token, "会话列表回归")
    tid = topo["id"]
    try:
        mp = pytest.MonkeyPatch()
        _mock_ai(mp, '{"analysis":"首轮分析","operations":[]}')
        try:
            first = client.post(
                f"/api/v1/topology/{tid}/ai/chat",
                headers=_auth(admin_token),
                json={"message": "请分析当前拓扑"},
            )
            assert first.status_code == 200, first.text
            session_id = first.json()["session_id"]
        finally:
            mp.undo()

        sessions = client.get(f"/api/v1/topology/{tid}/ai/sessions", headers=_auth(admin_token))
        assert sessions.status_code == 200, sessions.text
        rows = sessions.json()
        assert len(rows) == 1
        assert rows[0]["id"] == session_id
        assert rows[0]["title"]

        messages = client.get(
            f"/api/v1/topology/{tid}/ai/sessions/{session_id}/messages",
            headers=_auth(admin_token),
        )
        assert messages.status_code == 200, messages.text
        assert len(messages.json()) >= 2
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_legacy_assistant_json_message_normalized_for_display() -> None:
    """旧数据中 assistant 消息若为整段 JSON，输出时应提取 analysis 而非展示 JSON 原文。"""
    from datetime import datetime
    from types import SimpleNamespace

    from app.services.topology_chat import message_to_out

    row = SimpleNamespace(
        id=1, session_id=2, role="assistant",
        content='{"analysis":"这是历史分析结论","mode":"redraw","nodes":[]}',
        payload='{"analysis": "{\\"analysis\\":\\"这是历史分析结论\\"}"}',
        base_revision=1, created_at=datetime.now(),
    )
    out = message_to_out(row)  # type: ignore[arg-type]
    assert out["content"] == "这是历史分析结论"
    assert out["payload"]["analysis"] == "这是历史分析结论"
