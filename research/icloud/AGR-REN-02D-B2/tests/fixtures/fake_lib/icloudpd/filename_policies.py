def create_filename_builder(policy, cleaner):
    return lambda asset: cleaner(asset.synthetic_name_id7)
