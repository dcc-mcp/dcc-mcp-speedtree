from pathlib import Path

from dcc_mcp_core import parse_skill_md

from dcc_mcp_speedtree.server import SpeedTreeMcpServer

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGED_SKILLS_DIR = REPO_ROOT / "src" / "dcc_mcp_speedtree" / "skills"
EXPECTED_SKILLS = {
    "speedtree-discovery",
    "speedtree-export",
    "speedtree-official",
    "speedtree-nodes",
    "speedtree-pivot",
    "speedtree-production",
    "speedtree-live",
}
RECALL_CONTEXT_FIELDS = ("app_type", "domain", "workflow_stage", "task_category")


def test_registered_contracts_preserve_read_only_hints_and_packaged_scripts(tmp_path, monkeypatch):
    monkeypatch.setenv("DCC_MCP_DISABLE_DEFAULT_SKILL_PATHS", "1")
    exe = tmp_path / "SpeedTree_Modeler.exe"
    exe.write_bytes(b"metadata fixture; never launched")
    server = SpeedTreeMcpServer(executable=str(exe), enable_gateway_failover=False)
    try:
        server.register_builtin_actions()
        skills = {s["name"] for s in server.search_skills(dcc="speedtree")}
        assert skills == EXPECTED_SKILLS
        assert server.load_skill("speedtree-official")
        actions = [a for a in server.list_actions("speedtree") if a.get("skill_name") in skills]
        assert len(actions) == 34
        action_names = {action["name"] for action in actions}
        assert {
            "speedtree_pivot__inspect_raw",
            "speedtree_pivot__reconstruct_tree",
            "speedtree_pivot__bake_pivot",
            "speedtree_pivot__bake_batch",
            "speedtree_pivot__review_attachments",
            "speedtree_production__production_generate",
            "speedtree_production__validate_obj_budget",
            "speedtree_production__validate_obj_pair",
            "speedtree_production__validate_branch_structure",
            "speedtree_production__validate_card_planes",
            "speedtree_production__prepare_bare_project",
        } <= action_names
        plane_action = next(
            action
            for action in actions
            if action["name"] == "speedtree_production__validate_card_planes"
        )
        assert plane_action["annotations"]["read_only_hint"] is True
        for action in actions:
            assert Path(action["source_file"]).is_file()
            assert action["input_schema"]["type"] == "object"
            assert action["output_schema"]["type"] == "object"
            name = action["name"]
            if name.startswith("speedtree_live__"):
                reloads = name.split("__")[1] in {"live_revert", "live_apply", "live_undo"}
                reads = name.split("__")[1] in {"live_status", "live_screenshot"}
                assert action["annotations"]["read_only_hint"] is reads
                assert action["annotations"]["destructive_hint"] is reloads
                continue
            mutating = action["name"] in {
                "speedtree_export__export_batch",
            }
            assert action["annotations"]["read_only_hint"] is not (
                mutating
                or action["name"] == "speedtree_nodes__edit_graph"
                or action["name"]
                in {
                    "speedtree_production__production_generate",
                    "speedtree_production__prepare_bare_project",
                    "speedtree_pivot__reconstruct_tree",
                    "speedtree_pivot__bake_pivot",
                    "speedtree_pivot__bake_batch",
                    "speedtree_pivot__review_attachments",
                }
            )
            assert action["annotations"]["destructive_hint"] is mutating
            if mutating:
                assert action["execution"] == "async"
                assert action["annotations"]["deferred_hint"] is True
    finally:
        server.stop()


def test_all_skills_declare_complete_recall_context():
    packaged_dirs = sorted(p.parent for p in PACKAGED_SKILLS_DIR.glob("*/SKILL.md"))
    assert {p.name for p in packaged_dirs} == EXPECTED_SKILLS

    root_official_dir = REPO_ROOT / "skills" / "speedtree-official"
    assert (root_official_dir / "SKILL.md").read_bytes() == (
        PACKAGED_SKILLS_DIR / "speedtree-official" / "SKILL.md"
    ).read_bytes()

    skill_dirs = packaged_dirs + [root_official_dir]
    assert len(skill_dirs) == 8

    for skill_dir in skill_dirs:
        meta = parse_skill_md(str(skill_dir))
        assert meta is not None, skill_dir
        assert meta.validate() == [], (skill_dir, meta.validate())
        recall = meta.metadata.get("dcc-mcp.recall-context")
        assert isinstance(recall, dict), (skill_dir, meta.metadata)
        for field in RECALL_CONTEXT_FIELDS:
            value = recall.get(field)
            assert isinstance(value, str) and value.strip(), (skill_dir, field, recall)
        assert recall["app_type"] == "speedtree", (skill_dir, recall)
