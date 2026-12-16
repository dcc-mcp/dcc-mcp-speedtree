from dcc_mcp_core.skill import skill_entry, skill_success

from dcc_mcp_speedtree.foliage.flow import bake_batch


@skill_entry
def main(reconstruction_dirs, output_dir, reuse=False, **_kwargs):
    result = bake_batch(reconstruction_dirs, output_dir, reuse)
    return skill_success("Verified batch resources.", **result)


if __name__ == "__main__":
    from dcc_mcp_core.skill import run_main

    run_main(main)
