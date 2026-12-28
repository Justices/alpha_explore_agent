"""Build the provenance tags of a verified research result."""


def research_tags(request):
    tags = [f"DS:{request['dataset_id']}"]
    origin = request.get("origin_alpha_id")
    if origin:
        return tags + ["OPT_ALPHA", f"ORG:{origin}"]
    return tags + ["ORG_ALPHA"]
