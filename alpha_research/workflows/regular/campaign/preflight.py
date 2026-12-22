def pending_attributions(campaign):
    return [row for row in campaign.get("completed", [])
            if isinstance(row, dict) and row.get("attribution_status") in {"pending", "unresolved"}
            and row.get("alpha_ids")]

def receipt_dataset(campaign, receipt):
    index = receipt.get("item_index")
    items = campaign.get("items", [])
    if type(index) is int and 0 <= index < len(items) and isinstance(items[index], dict):
        dataset = items[index].get("dataset_id")
        if dataset == receipt.get("dataset_id") and isinstance(dataset, str):
            return dataset
    return None
