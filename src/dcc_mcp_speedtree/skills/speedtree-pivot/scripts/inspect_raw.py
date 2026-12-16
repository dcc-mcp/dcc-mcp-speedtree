from dcc_mcp_core.skill import skill_entry, skill_success

from dcc_mcp_speedtree.raw_xml import inspect_raw


@skill_entry
def main(path, **_kwargs):
    result = inspect_raw(path)
    return skill_success("Verified local inspect raw output.", **result)


if __name__ == "__main__":
    from dcc_mcp_core.skill import run_main

    run_main(main)
