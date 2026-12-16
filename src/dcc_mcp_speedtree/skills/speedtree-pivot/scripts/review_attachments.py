from dcc_mcp_core.skill import skill_entry, skill_success

from dcc_mcp_speedtree.foliage.review import review_attachments


@skill_entry
def main(reconstruction_dir, manifest_sha256, decisions, output_dir, **_kwargs):
    result = review_attachments(reconstruction_dir, manifest_sha256, decisions, output_dir)
    return skill_success("Read back the corrected hierarchy.", **result)


if __name__ == "__main__":
    from dcc_mcp_core.skill import run_main

    run_main(main)
