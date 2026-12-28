def normalize_request_path(path: str) -> str:
    value = (path or '').split('?', 1)[0]
    if not value.startswith('/'):
        value = f'/{value}'
    while '//' in value:
        value = value.replace('//', '/')
    return value
