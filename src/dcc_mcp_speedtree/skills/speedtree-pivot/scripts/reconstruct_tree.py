from dcc_mcp_core.skill import skill_entry, skill_success

from dcc_mcp_speedtree.foliage.flow import reconstruct_tree


@skill_entry
def main(fbx_path, output_dir, materials, landmarks=None, **_kwargs):
    result = reconstruct_tree(fbx_path, output_dir, materials, landmarks)
    return skill_success("Verified local reconstruct tree output.", **result)


if __name__ == "__main__":
    from dcc_mcp_core.skill import run_main

    run_main(main)
