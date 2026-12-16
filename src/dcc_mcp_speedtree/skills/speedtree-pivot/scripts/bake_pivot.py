from dcc_mcp_core.skill import skill_entry, skill_success

from dcc_mcp_speedtree.foliage.flow import bake_pivot


@skill_entry
def main(reconstruction_dir, output_dir, **_kwargs):
    result = bake_pivot(reconstruction_dir, output_dir)
    return skill_success("Verified local bake pivot output.", **result)


if __name__ == "__main__":
    from dcc_mcp_core.skill import run_main

    run_main(main)
