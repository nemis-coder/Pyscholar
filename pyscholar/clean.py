def _build_key(author_info, fields):
    """Build a composite key string from author_info fields."""
    parts = []
    for field, prefix, suffix in fields:
        val = author_info.get(field)
        parts.append((prefix + str(val) + suffix) if val is not None else (prefix + "None" + suffix))
    return ''.join(parts)


def _find_duplicates(G, fields):
    """Find authors with identical composite keys built from the given fields.
    Returns a dict mapping the key to a set of author IDs."""
    D = {}
    for i in G.author_info:
        key = _build_key(G.author_info[i], fields)
        D.setdefault(key, set()).add(i)

    # Filter to only groups with more than one author
    D = {k: v for k, v in D.items() if len(v) > 1}

    for i, (k, ids) in enumerate(D.items(), start=1):
        print("{}.- {}".format(i, k))
        print(ids)

    return D


def homonyms(G):
    """Find authors with identical names (potential duplicates)."""
    fields = [
        ('name', '', ''),
        ('surname', ' ', ''),
    ]
    return _find_duplicates(G, fields)


def same_info(G):
    """Find authors with identical name, affiliation, and country."""
    fields = [
        ('name', '', ''),
        ('surname', ' ', '\n'),
        ('affiliation-id', ' ', '. \n'),
        ('country', ' ', ''),
    ]
    return _find_duplicates(G, fields)
