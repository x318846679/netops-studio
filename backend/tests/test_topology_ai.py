"""拓扑 AI 绘制（自然语言 -> 演示拓扑）测试。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import ai_service, topology_ai


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def ai_config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "ai_config.json"
    monkeypatch.setenv("NETOPS_AI_CONFIG_PATH", str(path))
    monkeypatch.delenv("NETOPS_AI_API_KEY", raising=False)
    return path


def _create_topology(client, token: str, name: str) -> int:
    resp = client.post(
        "/api/v1/topology",
        headers=_auth(token),
        json={"name": name, "category": "lan"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def test_rule_draft_parses_counts_and_links():
    """规则解析：能识别数量、设备角色并按出现顺序连接相邻层级。"""
    nodes, edges = topology_ai.rule_draft(
        "互联网出口连接防火墙，防火墙下挂两台核心交换机，核心交换机连接三台接入交换机"
    )
    names = [node["name"] for node in nodes]
    assert "防火墙-01" in names
    assert sum(1 for name in names if name.startswith("核心交换机")) == 2
    assert sum(1 for name in names if name.startswith("接入交换机")) == 3

    key_to_type = {node["key"]: node["device_type"] for node in nodes}
    assert any(key_to_type[e["source"]] == "firewall" and key_to_type[e["target"]] == "switch"
               for e in edges)
    # 防火墙必须连接到核心交换机，核心交换机也要连到接入交换机
    layers = {node["key"]: node["layer"] for node in nodes}
    assert any(layers[e["source"]] == 2 and layers[e["target"]] == 3 for e in edges)
    assert any(layers[e["source"]] == 3 and layers[e["target"]] == 5 for e in edges)


def test_rule_draft_falls_back_to_default_demo():
    """描述里没有可识别设备时，给出标准三层演示拓扑。"""
    nodes, edges = topology_ai.rule_draft("画一张演示用的网络拓扑图")
    assert len(nodes) >= 8
    assert edges
    assert any(node["device_type"] == "network_cloud" for node in nodes)
    assert any(node["device_type"] == "server" for node in nodes)


def test_normalize_draft_drops_invalid_edges_and_layouts_layers():
    raw = {
        "nodes": [
            {"key": "core1", "name": "核心交换机-01", "device_type": "核心交换机", "layer": 3},
            {"id": "acc1", "name": "接入交换机-01", "type": "switch"},
            {"key": "core1", "name": "核心交换机-01", "device_type": "switch"},
        ],
        "edges": [
            {"from": "core1", "to": "acc1"},
            {"source": "core1", "target": "missing"},
            {"source": "core1", "target": "core1"},
        ],
    }
    nodes, edges = topology_ai.normalize_draft(raw)
    assert len(nodes) == 3
    keys = [node["key"] for node in nodes]
    assert len(set(keys)) == 3
    assert all(node["device_type"] == "switch" for node in nodes)
    assert all(node["pos_x"] > 0 and node["pos_y"] > 0 for node in nodes)
    assert edges == [{
        "source": "core1", "target": "acc1", "label": None,
        "line_style": "straight", "link_role": "physical",
    }]
    # 同层节点 y 相同且横向不重叠；接入层在核心层下方
    core_nodes = [n for n in nodes if n["name"].startswith("核心交换机")]
    assert core_nodes[0]["pos_y"] == core_nodes[1]["pos_y"] == 90 + 3 * 170
    assert core_nodes[0]["pos_x"] != core_nodes[1]["pos_x"]
    acc = next(n for n in nodes if n["name"] == "接入交换机-01")
    assert acc["pos_y"] == 90 + 5 * 170


def test_ai_generate_rule_fallback_creates_demo_topology(
    client, admin_token: str, ai_config_path: Path
) -> None:
    tid = _create_topology(client, admin_token, "AI 绘制-规则降级")
    try:
        resp = client.post(
            f"/api/v1/topology/{tid}/ai-generate",
            headers=_auth(admin_token),
            json={
                "description": "两台核心交换机连接三台接入交换机，接入交换机连接办公电脑",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "rule"
        assert data["applied"] is True
        assert data["created_nodes"] == len(data["nodes"])
        assert data["created_edges"] == len(data["edges"])
        assert data["created_nodes"] >= 5
        # 每个示意设备都带应做的网络配置
        assert all(node.get("config_note") for node in data["nodes"])
        # 拓扑专业介绍：原理、应用场景、设计要点
        intro = data["intro"]
        assert intro and intro["principle"]
        assert intro["scenarios"] and intro["key_points"]

        nodes = client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(admin_token)).json()
        assert len(nodes) == data["created_nodes"]
        # 全部为示意设备，不关联真实资产
        assert all(node["device_id"] is None for node in nodes)
        assert all(node["node_type"] == "device" for node in nodes)
        # 配置已落库：接入交换机提到 VLAN/Trunk，核心交换机提到路由/网关
        by_name = {n["name"]: n for n in nodes}
        core = next(n for n in nodes if "核心交换机" in n["name"])
        assert "VLAN" in core["config_note"] or "OSPF" in core["config_note"]
        assert any("接入交换机" in name for name in by_name)
        edges = client.get(f"/api/v1/topology/{tid}/edges", headers=_auth(admin_token)).json()
        assert len(edges) == data["created_edges"]
        assert all(edge["is_decorative"] for edge in edges)
        assert all(edge["link_id"] is None for edge in edges)

        # 拓扑详情返回专业介绍，版本快照与恢复保留介绍与节点配置
        detail = client.get(f"/api/v1/topology/{tid}", headers=_auth(admin_token)).json()
        assert detail["design_intro"]["principle"] == intro["principle"]
        snapshot = client.get(f"/api/v1/topology/{tid}/snapshot", headers=_auth(admin_token)).json()
        assert snapshot["design_intro"]["principle"] == intro["principle"]
        assert all(n["config_note"] for n in snapshot["nodes"])
        saved = client.post(f"/api/v1/topology/{tid}/save", headers=_auth(admin_token))
        restored = client.post(
            f"/api/v1/topology/{tid}/restore", headers=_auth(admin_token),
            json={"version": saved.json()["version"]},
        )
        assert restored.status_code == 200, restored.text
        assert restored.json()["design_intro"]["principle"] == intro["principle"]
        assert all(n["config_note"] for n in restored.json()["nodes"])
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_ai_generate_uses_model_when_enabled(
    client, admin_token: str, ai_config_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = client.put(
        "/api/v1/ai/config",
        headers=_auth(admin_token),
        json={
            "enabled": True,
            "base_url": "https://llm.example.com/v1",
            "model": "test-model",
            "api_key": "sk-test-secret",
        },
    )
    assert cfg.status_code == 200, cfg.text

    captured: dict[str, object] = {}

    def fake_call(config, api_key, messages):
        captured["messages"] = messages
        return json.dumps({
            "name": "演示拓扑",
            "principle": "出口层经防火墙接入双核心，核心与服务器区通过三层路由互通，实现分区隔离与冗余转发。",
            "scenarios": ["企业总部办公网", "服务器区受控访问"],
            "key_points": ["核心双机冗余", "防火墙按最小权限放行"],
            "nodes": [
                {"key": "fw", "name": "总部防火墙", "device_type": "firewall", "layer": 2,
                 "device_ip": "10.0.0.1",
                 "config": "划分 trust/untrust 安全域；放行 443/22 管理端口；开启会话日志与 NAT。"},
                {"key": "core", "name": "核心交换机-01", "device_type": "switch", "layer": 3,
                 "config": "配置管理 VLAN 与 Loopback0；VLANIF 作业务网关；OSPF Area 0。"},
                {"key": "srv", "name": "业务服务器", "device_type": "server", "layer": 6},
            ],
            "edges": [
                {"source": "fw", "target": "core", "label": "10GE"},
                {"source": "core", "target": "srv"},
            ],
        }), {"total_tokens": 10}

    monkeypatch.setattr(ai_service, "call_model", fake_call)
    tid = _create_topology(client, admin_token, "AI 绘制-模型生成")
    try:
        resp = client.post(
            f"/api/v1/topology/{tid}/ai-generate",
            headers=_auth(admin_token),
            json={"description": "防火墙连接核心交换机，核心交换机连接业务服务器"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "ai"
        assert data["model"] == "test-model"
        assert data["created_nodes"] == 3
        assert data["created_edges"] == 2
        assert data["edges"][0]["label"] == "10GE"
        assert data["intro"]["principle"].startswith("出口层经防火墙接入双核心")
        assert data["intro"]["scenarios"] == ["企业总部办公网", "服务器区受控访问"]
        assert data["intro"]["key_points"][0] == "核心双机冗余"

        messages = captured["messages"]
        assert messages[0]["role"] == "system"
        assert "device_type" in messages[0]["content"]
        assert "config" in messages[0]["content"]
        assert "防火墙连接核心交换机" in messages[1]["content"]

        nodes = client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(admin_token)).json()
        by_name = {node["name"]: node for node in nodes}
        assert by_name["总部防火墙"]["device_ip"] == "10.0.0.1"
        # 使用模型给出的设备配置；未给出配置的节点按类型自动补齐
        assert "trust/untrust" in by_name["总部防火墙"]["config_note"]
        assert "OSPF" in by_name["核心交换机-01"]["config_note"]
        assert by_name["业务服务器"]["config_note"]
        # 分层布局：防火墙在核心交换机上方，核心交换机在服务器上方
        assert by_name["总部防火墙"]["pos_y"] < by_name["核心交换机-01"]["pos_y"]
        assert by_name["核心交换机-01"]["pos_y"] < by_name["业务服务器"]["pos_y"]
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_ai_generate_append_mode_keeps_existing_nodes(
    client, admin_token: str, ai_config_path: Path
) -> None:
    tid = _create_topology(client, admin_token, "AI 绘制-追加模式")
    try:
        existing = client.post(
            f"/api/v1/topology/{tid}/nodes", headers=_auth(admin_token),
            json={"node_type": "device", "name": "原有核心交换机", "device_type": "switch"},
        )
        assert existing.status_code == 200, existing.text

        resp = client.post(
            f"/api/v1/topology/{tid}/ai-generate",
            headers=_auth(admin_token),
            json={
                "description": "防火墙连接两台服务器",
                "replace": False,
            },
        )
        assert resp.status_code == 200, resp.text
        nodes = client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(admin_token)).json()
        assert any(node["name"] == "原有核心交换机" for node in nodes)
        assert len(nodes) == 1 + resp.json()["created_nodes"]

        # 覆盖模式会清空原有内容
        replaced = client.post(
            f"/api/v1/topology/{tid}/ai-generate",
            headers=_auth(admin_token),
            json={"description": "防火墙连接两台服务器", "replace": True},
        )
        assert replaced.status_code == 200, replaced.text
        nodes_after = client.get(f"/api/v1/topology/{tid}/nodes", headers=_auth(admin_token)).json()
        assert all(node["name"] != "原有核心交换机" for node in nodes_after)
        assert len(nodes_after) == replaced.json()["created_nodes"]
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_normalize_draft_fills_missing_config_and_intro():
    """模型漏给节点配置/拓扑介绍时，按设备类型与节点组成自动补齐。"""
    raw = {"nodes": [
        {"key": "a", "name": "接入交换机-01", "device_type": "switch", "layer": 5},
        {"key": "b", "name": "服务器", "device_type": "server", "layer": 6},
    ]}
    nodes, _ = topology_ai.normalize_draft(raw)
    assert "VLAN" in nodes[0]["config_note"]
    assert "VLAN" in nodes[1]["config_note"] or "防火墙" in nodes[1]["config_note"]
    intro = topology_ai.normalize_intro(raw, nodes)
    assert intro["principle"]
    assert intro["scenarios"]
    assert intro["key_points"]


def test_rule_draft_recognizes_single_arm_routing_scenario():
    """「单臂路由」必须生成单臂路由结构，而非固定三层演示图。"""
    nodes, edges = topology_ai.rule_draft("生成一个单臂路由拓扑")
    assert len(nodes) == 4
    assert len(edges) == 3
    assert any("单臂路由" in n["name"] for n in nodes)
    assert any(n["device_type"] == "switch" for n in nodes)
    assert sum(1 for n in nodes if n["device_type"] == "terminal") == 2
    assert any("Trunk" in (e.get("label") or "") for e in edges)
    assert any("dot1q" in (n.get("config_note") or "") for n in nodes)
    intro = topology_ai.normalize_intro(None, nodes)
    assert "单臂路由" in intro["principle"]


def test_rule_draft_recognizes_hq_branch_and_dual_core():
    """特定场景描述生成对应结构，不回退默认三层图。"""
    nodes, edges = topology_ai.rule_draft("总部和分支通过专线互联，分支下挂办公终端")
    names = [n["name"] for n in nodes]
    assert any("总部" in name for name in names)
    assert any("分支" in name for name in names)
    assert any("专线" in (e.get("label") or "") for e in edges)

    nodes2, edges2 = topology_ai.rule_draft("画一个双核心冗余拓扑")
    cores = [n for n in nodes2 if "核心交换机" in n["name"]]
    assert len(cores) == 2
    assert any(e.get("link_role") == "backup" for e in edges2)


def test_generate_topology_allocates_enough_tokens_and_reports_fallback(
    client, admin_token: str, ai_config_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """结构化拓扑生成给足 max_tokens；AI 失败时明确标识降级原因。"""
    cfg = client.put(
        "/api/v1/ai/config",
        headers=_auth(admin_token),
        json={
            "enabled": True,
            "base_url": "https://llm.example.com/v1",
            "model": "test-model",
            "api_key": "sk-test-secret",
            "max_tokens": 1200,
        },
    )
    assert cfg.status_code == 200, cfg.text

    seen: dict[str, object] = {}

    def fake_call(config, api_key, messages):
        seen["max_tokens"] = config["max_tokens"]
        return json.dumps({
            "nodes": [
                {"key": "r", "name": "单臂路由器", "device_type": "router", "layer": 1},
                {"key": "sw", "name": "VLAN 交换机", "device_type": "switch", "layer": 5},
            ],
            "edges": [{"source": "r", "target": "sw", "label": "Trunk VLAN10/20"}],
        }), None

    monkeypatch.setattr(ai_service, "call_model", fake_call)
    tid = _create_topology(client, admin_token, "AI 额度与降级")
    try:
        resp = client.post(
            f"/api/v1/topology/{tid}/ai-draft",
            headers=_auth(admin_token),
            json={"description": "生成一个单臂路由拓扑"},
        )
        assert resp.status_code == 200, resp.text
        assert seen["max_tokens"] >= 4096
        assert resp.json()["source"] == "ai"
        assert resp.json()["fallback_reason"] is None

        def failing_call(config, api_key, messages):
            raise RuntimeError("模拟大模型不可用")

        monkeypatch.setattr(ai_service, "call_model", failing_call)
        draft2 = client.post(
            f"/api/v1/topology/{tid}/ai-draft",
            headers=_auth(admin_token),
            json={"description": "生成一个单臂路由拓扑"},
        )
        assert draft2.status_code == 200, draft2.text
        assert draft2.json()["source"] == "rule"
        assert "模拟大模型不可用" in (draft2.json()["fallback_reason"] or "")
        assert any("单臂路由" in n["name"] for n in draft2.json()["nodes"])
    finally:
        client.delete(f"/api/v1/topology/{tid}", headers=_auth(admin_token))


def test_call_model_reports_reasoning_token_exhaustion(monkeypatch: pytest.MonkeyPatch) -> None:
    """推理型模型耗尽 max_tokens 时给出可操作提示。"""
    import httpx

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{
                "finish_reason": "length",
                "message": {"role": "assistant", "content": None, "reasoning_content": "thinking..."},
            }]}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    from app.core.errors import AppError

    with pytest.raises(AppError, match="max_tokens"):
        ai_service.call_model(
            {"base_url": "https://llm.example.com/v1", "model": "m",
             "temperature": 0.2, "max_tokens": 1200, "timeout_seconds": 10},
            "sk-test",
            [{"role": "user", "content": "hi"}],
        )


def test_normalize_draft_keeps_edge_link_role():
    """AI 生成的连线角色被保留：未给时默认物理链路，非法值回退物理链路。"""
    raw = {
        "nodes": [
            {"key": "r", "name": "出口路由器", "device_type": "router", "layer": 1},
            {"key": "fw", "name": "防火墙", "device_type": "firewall", "layer": 2},
            {"key": "core", "name": "核心交换机", "device_type": "switch", "layer": 3},
            {"key": "svr", "name": "服务器", "device_type": "server", "layer": 6},
        ],
        "edges": [
            {"source": "r", "target": "fw", "label": "10GE"},
            {"source": "fw", "target": "core", "label": "主备", "link_role": "backup"},
            {"source": "r", "target": "core", "label": "管理流量", "link_role": "logical"},
            {"source": "core", "target": "svr", "label": "未知", "link_role": "weird"},
        ],
    }
    _, edges = topology_ai.normalize_draft(raw)
    assert [edge["link_role"] for edge in edges] == ["physical", "backup", "logical", "physical"]
