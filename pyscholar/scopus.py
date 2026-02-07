import configparser
import os
import time
import queue
import threading
import logging
import requests
import itertools as it
import math
import pandas as pd
import pickle

logger = logging.getLogger(__name__)


class Quota_Exceeded(Exception):
    def __str__(self):
        return "You have exceeded the quotas on all your keys."


class Key_Exception(Exception):
    def __str__(self):
        return "Scopus key not set."


class Alias_Exception(Exception):
    def __init__(self, author_id, alias):
        self.author_id = str(author_id)
        self.alias = alias

    def __str__(self):
        return "The given author_id has an alias"


class Scopus_Exception(Exception):
    def __init__(self, resp):
        self.code = resp.status_code
        if resp.status_code != 500:
            data = resp.json()
            logger.debug("Scopus error response: %s", data)
            status = data['service-error']['status']
            self.statusCode = status['statusCode']
            self.statusText = status['statusText']
        else:
            self.statusCode = 500
            self.statusText = "Internal Server Error"

    def __str__(self):
        return "%s: %s" % (self.statusCode, self.statusText)


# Scopus keys
keys = configparser.ConfigParser()
pyscholarDir = os.path.join(os.path.expanduser("~"), ".pyscholar")
keys.read(os.path.join(pyscholarDir, 'keys.cfg'))
KEY_ARRAY = keys.get('Keys', 'Scopus').split(',')
key_index = 0
MY_API_KEY = KEY_ARRAY[key_index]

# Connection parameters
wait_time = 5
attempts = 5
num_fetch_threads = 10
Errors = []

if MY_API_KEY == "":
    ans = input("Scopus key not set. Do you want to set it now? (y/n) ")
    if ans.lower() == 'y':
        key = input("Your scopus api key: ")
        keys.set('Keys', 'Scopus', key)
        with open(os.path.join(pyscholarDir, 'keys.cfg'), 'w') as cfgfile:
            keys.write(cfgfile)
        MY_API_KEY = key
    else:
        raise Key_Exception

# API URLs
search_api_author_url = "http://api.elsevier.com/content/search/author?"
search_api_scopus_url = "http://api.elsevier.com/content/search/scopus?"
search_api_abstract_url = "http://api.elsevier.com/content/abstract/scopus_id/"
search_api_author_id_url = "http://api.elsevier.com/content/author/author_id/"
search_api_affiliation_url = "http://api.elsevier.com/content/search/affiliation?"
retrieve_api_affiliation_url = "http://api.elsevier.com/content/affiliation/affiliation_id/"

headers = {"Accept": "application/json", "X-ELS-APIKey": MY_API_KEY}

# Caches
scopus_authors_by_idpapers_cache = {}
scopus_papers_by_authorid_cache = {}
scopus_papers_by_authorid_noyear_cache = {}
scopus_references_by_idpaper_cache = {}
scopus_paper_info_cache = {}
scopus_author_info = {}
scopus_affiliation_info = {}
scopus_author_scopus_id_by_name_cache = {}

_ALL_CACHES = (
    scopus_authors_by_idpapers_cache,
    scopus_papers_by_authorid_cache,
    scopus_papers_by_authorid_noyear_cache,
    scopus_references_by_idpaper_cache,
    scopus_paper_info_cache,
    scopus_author_info,
    scopus_affiliation_info,
    scopus_author_scopus_id_by_name_cache,
)

_CACHE_NAMES = (
    'scopus_authors_by_idpapers_cache',
    'scopus_papers_by_authorid_cache',
    'scopus_papers_by_authorid_noyear_cache',
    'scopus_references_by_idpaper_cache',
    'scopus_paper_info_cache',
    'scopus_author_info',
    'scopus_affiliation_info',
    'scopus_author_scopus_id_by_name_cache',
)


def _ensure_list(value):
    """Convert a single string to a one-element list if needed."""
    if isinstance(value, str):
        return [value]
    return value


def save_cache(filename=None):
    if filename is None:
        filename = "lastsession.ch"
    with open(filename, "wb") as f:
        pickle.dump(_ALL_CACHES, f)


def load_caches(filename=None):
    global scopus_authors_by_idpapers_cache
    global scopus_papers_by_authorid_cache
    global scopus_papers_by_authorid_noyear_cache
    global scopus_references_by_idpaper_cache
    global scopus_paper_info_cache
    global scopus_author_info
    global scopus_affiliation_info
    global scopus_author_scopus_id_by_name_cache

    if filename is None:
        filename = "lastsession.ch"
    with open(filename, "rb") as f:
        caches = pickle.load(f)

    (scopus_authors_by_idpapers_cache,
     scopus_papers_by_authorid_cache,
     scopus_papers_by_authorid_noyear_cache,
     scopus_references_by_idpaper_cache,
     scopus_paper_info_cache,
     scopus_author_info,
     scopus_affiliation_info,
     scopus_author_scopus_id_by_name_cache) = caches


def requests_get_wrapper(url):
    resp = requests.get(url, headers=headers)
    t = 0
    logger.debug("Request: %s", url)
    while resp.status_code not in (200, 300) and t < attempts:
        if resp.status_code == 429:
            _new_key()
            resp = requests.get(url, headers=headers)
        else:
            time.sleep(wait_time)
            logger.debug("Retry %d, status: %d", t, resp.status_code)
            resp = requests.get(url, headers=headers)
            t += 1
    if resp.status_code in (200, 300):
        return resp
    raise Scopus_Exception(resp)


def _new_key():
    global MY_API_KEY
    global key_index
    global headers
    key_index += 1
    if key_index >= len(KEY_ARRAY):
        raise Quota_Exceeded
    MY_API_KEY = KEY_ARRAY[key_index]
    headers = {"Accept": "application/json", "X-ELS-APIKey": MY_API_KEY}


def find_affiliation_scopus_id_by_name(organization=""):
    """
    Returns a DataFrame with all matches found by searching for an affiliation name.
    """
    searchQuery = "query=affil(" + organization + ")"
    resp = requests_get_wrapper(search_api_affiliation_url + searchQuery)

    data = resp.json()['search-results']
    if data["opensearch:totalResults"] == '0':
        return None

    records = []
    for entry in data['entry']:
        ident = entry['dc:identifier'].split(":")[1]
        name_variants = []
        if 'name-variant' in entry:
            for nv in entry['name-variant']:
                name_variants.append(nv['$'])

        records.append({
            'id': str(ident),
            'affiliation_name': entry['affiliation-name'],
            'identifier': str(entry['dc:identifier']),
            'eid': str(entry["eid"]),
            'document_count': int(entry['document-count']),
            'country': str(entry.get('country', '')),
            'city': str(entry.get('city', '')),
            'name_variant': name_variants,
        })

    df = pd.DataFrame(records)
    df.sort_values('document_count', ascending=False, inplace=True)
    df.reset_index(drop=True, inplace=True)
    return df


def affiliation_info(af_id, strict=True):
    af_id = str(af_id)
    if af_id in scopus_affiliation_info:
        return scopus_affiliation_info[af_id]

    try:
        resp = requests_get_wrapper(retrieve_api_affiliation_url + af_id)
    except Exception as e:
        if strict:
            raise
        return None

    data = resp.json()["affiliation-retrieval-response"]
    scopus_affiliation_info[af_id] = data
    return data


def search_affiliation_by_id(list_scopus_id_affiliation):
    """
    Returns a dictionary where the key is the affiliation ID and the value
    is a dictionary with: date_created, preferred_name, author_count, document_count.

    :param list_scopus_id_affiliation: Single ID string or list of ID strings.
    :returns: Dictionary of affiliation attributes keyed by ID.
    """
    list_scopus_id_affiliation = _ensure_list(list_scopus_id_affiliation)
    dict_affiliation_by_id = {}

    for id_affiliation in list_scopus_id_affiliation:
        resp = requests_get_wrapper(retrieve_api_affiliation_url + str(id_affiliation))
        data = resp.json()["affiliation-retrieval-response"]

        date_parts = data["institution-profile"]['date-created']
        date_created = "{day}/{month}/{year}".format(
            day=date_parts['@day'],
            month=date_parts['@month'],
            year=date_parts['@year'],
        )

        dict_affiliation_by_id[id_affiliation] = {
            'date_created': date_created,
            'preferred_name': data["institution-profile"]['preferred-name'],
            'author_count': int(data['coredata']['author-count']),
            'document_count': int(data['coredata']['document-count']),
        }
    return dict_affiliation_by_id


def _compute_pagination_chunks(total_count, page_size=200, max_start=5000):
    """Compute pagination start offsets for Scopus API calls."""
    iterations = math.ceil(total_count / float(page_size))
    chunks = [0]
    for i in range(1, int(iterations) + 1):
        start = (page_size * i) + 1
        if start + page_size <= max_start:
            chunks.append(start)
        else:
            if max_start - page_size + 1 not in chunks:
                chunks.append(max_start - page_size + 1)
            break
    return chunks


def get_authors_by_id_affiliation(list_scopus_id_affiliation):
    """
    Returns a dictionary where the key is the affiliation ID and the value
    is a set of author IDs belonging to that affiliation.

    :param list_scopus_id_affiliation: Single ID string or list of ID strings.
    :returns: Dictionary mapping affiliation IDs to sets of author IDs.
    """
    list_scopus_id_affiliation = _ensure_list(list_scopus_id_affiliation)
    authors_by_id_affiliation = {}

    for id_affiliation in list_scopus_id_affiliation:
        affiliation_attributes = search_affiliation_by_id(id_affiliation)
        author_count = affiliation_attributes[id_affiliation]["author_count"]
        chunks = _compute_pagination_chunks(author_count)

        ids_author = set()
        for chunk_start in chunks:
            count = 199 if chunk_start == 4801 else 200
            fields = "&field=dc:identifier&count={}&start={}".format(count, chunk_start)
            searchQuery = "query=AF-ID({})".format(id_affiliation)
            resp = requests_get_wrapper(search_api_author_url + searchQuery + fields)

            data = resp.json()['search-results']
            if data["opensearch:totalResults"] == '0':
                return None
            for entry in data['entry']:
                authorId = entry['dc:identifier'].split(':')[1]
                ids_author.add(str(authorId))

        authors_by_id_affiliation[id_affiliation] = ids_author

    return authors_by_id_affiliation


def get_references_by_paper(list_scopus_id_paper):
    """
    Returns a dictionary where the key is the paper ID and the value
    is a set of IDs of papers cited by that paper.

    :param list_scopus_id_paper: Single ID string or list of ID strings.
    :returns: Dictionary mapping paper IDs to sets of referenced paper IDs.
    """
    list_scopus_id_paper = _ensure_list(list_scopus_id_paper)
    references_by_paper = {}

    for id_paper in list_scopus_id_paper:
        if id_paper in scopus_references_by_idpaper_cache:
            if len(scopus_references_by_idpaper_cache[id_paper]) == 0:
                logger.info("No references found for paper %s", id_paper)
            references_by_paper[id_paper] = scopus_references_by_idpaper_cache[id_paper]
        else:
            resp = requests_get_wrapper(search_api_abstract_url + id_paper + "?view=REF")
            data = resp.json()

            if data['abstracts-retrieval-response'] is not None:
                refs = data['abstracts-retrieval-response']['references']['reference']
                references_ids = {str(ref['scopus-id']) for ref in refs}
                references_by_paper[id_paper] = references_ids
                scopus_references_by_idpaper_cache[id_paper] = references_ids
            else:
                logger.info("No references found for paper %s", id_paper)
                scopus_references_by_idpaper_cache[id_paper] = set()

    return references_by_paper


def get_cache_references_by_idpaper():
    """Returns the cached paper references dictionary."""
    return scopus_references_by_idpaper_cache


def get_common_papers(id_author_1="", id_author_2=""):
    """
    Returns the intersection of papers between two authors.

    :param id_author_1: ID of the first author.
    :param id_author_2: ID of the second author.
    :returns: Set of paper IDs in common.
    """
    if not id_author_1 or not id_author_2:
        raise ValueError("Both author IDs must be provided")

    papers_author_1 = get_papers([id_author_1])[id_author_1]
    papers_author_2 = get_papers([id_author_2])[id_author_2]
    return papers_author_1.intersection(papers_author_2)


def paper_info(id_paper):
    """Returns a dictionary with basic information about the paper."""
    id_paper = str(id_paper)

    if id_paper in scopus_paper_info_cache:
        return scopus_paper_info_cache[id_paper]

    fields = "?field=prism:publicationName,title,prism:coverDate,prism:aggregationType"
    resp = requests_get_wrapper(search_api_abstract_url + id_paper + fields)
    data = resp.json()

    coredata = data['abstracts-retrieval-response']['coredata']
    D = {
        "title": coredata['dc:title'],
        "type": str(coredata.get('prism:aggregationType')) if coredata.get('prism:aggregationType') else None,
        "date": str(coredata['prism:coverDate']),
        "venue": coredata.get('prism:publicationName'),
        "authors": get_authors_from_paper(id_paper),
    }

    scopus_paper_info_cache[id_paper] = D
    return D


def _thread_maker(f, info_label):
    def worker(q, worker_id):
        while True:
            logger.debug("Fetching %s. Worker %d", info_label, worker_id)
            x_id = q.get()
            try:
                f(str(x_id))
            except Exception as e:
                logger.error("Error fetching %s for %s: %s", info_label, x_id, e)
                Errors.append((info_label, e))
            q.task_done()
    return worker


def _download_info(lst, f_thread):
    q = queue.Queue()
    for x in lst:
        q.put(x)

    m = min(len(lst), num_fetch_threads)
    for i in range(m):
        worker = threading.Thread(target=f_thread, args=(q, i))
        worker.daemon = True
        worker.start()

    q.join()


def download_author_info(author_ids):
    def f(author_id):
        return author_info(author_id, strict=False)
    _download_info(author_ids, _thread_maker(f, "author info"))


def download_paper_info(paper_ids):
    _download_info(paper_ids, _thread_maker(paper_info, "paper info"))


def download_publications(author_ids, strict=False):
    def f(author_id):
        return get_publications(author_id, strict=strict)
    _download_info(author_ids, _thread_maker(f, "publications by author"))


def download_authors_from_papers(paper_ids):
    _download_info(paper_ids, _thread_maker(get_authors_from_paper, "authors by paper"))


def download_affiliation_info(af_ids, strict=True):
    def f(af_id):
        return affiliation_info(af_id, strict=strict)
    _download_info(af_ids, _thread_maker(f, "affiliation information"))


def author_info(author_id, strict=False):
    """Returns a dictionary with basic information about the author_id.
    If strict is set to True then an alias response will result in an Alias_Exception.
    Otherwise, the information associated by the alias is returned."""

    if str(author_id) in scopus_author_info:
        cached = scopus_author_info[str(author_id)]
        if isinstance(cached, Alias_Exception):
            raise cached
        return cached

    fields = "?field=given-name,surname,affiliation-city,affiliation-country,affiliation-id,document-count"
    D = {}
    searchQuery = str(author_id)

    resp = requests_get_wrapper(search_api_author_id_url + searchQuery + fields)
    data = resp.json()
    logger.debug("Author info for %s: %s", author_id, data)

    if 'alias' in data['author-retrieval-response']:
        s = data['author-retrieval-response']['alias']['prism:url']
        idlst = []
        if isinstance(s, list):
            for x in s:
                for y in x:
                    y = x[y]
                    aidx = y.find("author_id")
                    idlst.append(y[aidx + 10:])
        else:
            aidx = s.find("author_id")
            idlst.append(s[aidx + 10:])

        if strict:
            e = Alias_Exception(author_id, idlst)
            scopus_author_info[str(author_id)] = e
            raise e

        author_id = idlst[0]
        searchQuery = str(author_id)
        resp = requests_get_wrapper(search_api_author_id_url + searchQuery + fields)
        data = resp.json()

    data = data['author-retrieval-response'][0]

    if isinstance(data, list):
        data = data[0]['author-profile']

    if isinstance(data, dict):
        if 'coredata' in data and 'document-count' in data['coredata']:
            doc_count = data['coredata']['document-count']
            D['document-count'] = 100 if doc_count is None else int(doc_count)

        if 'author-profile' in data:
            data = data['author-profile']

        if 'name-variant' in data:
            lst = data['name-variant']
            if isinstance(lst, dict):
                lst = [lst]
            D['document-count'] = sum(int(x['@doc-count']) for x in lst)

    D['name'] = data['preferred-name']['given-name']
    D['surname'] = data['preferred-name']['surname']

    if 'document-count' not in D:
        if 'coredata' in data:
            doc_count = data['coredata']['document-count']
            D['document-count'] = 100 if doc_count is None else int(doc_count)

    if 'affiliation-current' in data:
        aff = data['affiliation-current']
        D['affiliation-id'] = aff.get('@id')
        D['country'] = aff.get('affiliation-country')
        D['city'] = aff.get('affiliation-city')

    scopus_author_info[str(author_id)] = D
    return D


def get_title_abstract_by_idpaper(id_paper=""):
    """
    Returns a tuple with (id, title, abstract) of the paper.

    :param id_paper: ID of the paper.
    :returns: Tuple of (id_paper, title, abstract).
    """
    fields = "?field=dc:description,title"
    resp = requests_get_wrapper(search_api_abstract_url + id_paper + fields)
    data = resp.json()["abstracts-retrieval-response"]["coredata"]
    return (id_paper, data['dc:title'], data['dc:description'])


def search_author(list_scopus_id_author, strict=False):
    """
    Returns a dictionary where the key is the author ID and the value
    is a dictionary with: name, surname, h-index, coauthor-count, document-count.

    :param list_scopus_id_author: Single ID string or list of ID strings.
    :param strict: If True, raise Alias_Exception for aliased IDs.
    :returns: Dictionary of author attributes keyed by ID.
    """
    fields = "?field=dc:identifier,given-name,surname,h-index,coauthor-count,document-count"
    dict_authors = {}
    list_scopus_id_author = _ensure_list(list_scopus_id_author)

    for id_author in list_scopus_id_author:
        searchQuery = str(id_author)
        resp = requests_get_wrapper(search_api_author_id_url + searchQuery + fields)

        if resp.status_code != 200:
            raise Scopus_Exception(resp)
        data = resp.json()

        if 'alias' in data['author-retrieval-response']:
            s = data['author-retrieval-response']['alias']['prism:url']
            aidx = s.find("author_id")

            if strict:
                raise Alias_Exception(id_author, s[aidx + 10:])

            id_author = s[aidx + 10:]
            searchQuery = str(id_author)
            resp = requests_get_wrapper(search_api_author_id_url + searchQuery + fields)
            if resp.status_code != 200:
                raise Scopus_Exception(resp)
            data = resp.json()

        data = data['author-retrieval-response'][0]
        attributes = {
            'name': data['preferred-name']['given-name'],
            'surname': data['preferred-name']['surname'],
            'h-index': int(data['h-index']) if data['h-index'] is not None else 0,
            'coauthor-count': int(data['coauthor-count']) if data['coauthor-count'] is not None else 0,
            'document-count': int(data['coredata']['document-count']) if data['coredata']['document-count'] is not None else 0,
        }
        dict_authors[id_author] = attributes

    return dict_authors


def get_coauthors(id_author, min_year="", max_year="", dict_knowledge=None):
    """
    Returns a tuple of (id_author, set_of_coauthors, papers_with_coauthors)
    for the given author within a time interval.

    :param id_author: Author ID string.
    :param min_year: Start year filter.
    :param max_year: End year filter.
    :param dict_knowledge: Pre-existing knowledge of paper->authors mapping.
    :returns: Tuple of (id_author, coauthor_set, papers_dict).
    """
    if dict_knowledge is None:
        dict_knowledge = {}
    scopus_authors_by_idpapers_cache.update(dict_knowledge)
    papers_author = get_papers([id_author], min_year, max_year)[id_author]
    papers_with_coauthors = {}
    list_authors = set()

    for paper in papers_author:
        if paper in scopus_authors_by_idpapers_cache:
            for coauthor in scopus_authors_by_idpapers_cache[paper]:
                if coauthor != id_author:
                    list_authors.add(coauthor)
                    papers_with_coauthors.setdefault(coauthor, []).append(paper)
        else:
            authors = get_ids_authors_by_id_paper(paper)
            scopus_authors_by_idpapers_cache.update(authors)
            for author in authors[paper]:
                if author != id_author:
                    list_authors.add(author)
                    papers_with_coauthors.setdefault(author, []).append(paper)

    return (id_author, list_authors, papers_with_coauthors)


def get_cache_papers():
    """Returns the cached papers-by-author dictionary."""
    return scopus_authors_by_idpapers_cache


def get_authors_from_paper(id_paper):
    """Returns the list of author IDs from the given paper."""

    if id_paper in scopus_authors_by_idpapers_cache:
        return scopus_authors_by_idpapers_cache[id_paper]

    fields = "?field=dc:description,authors"
    searchQuery = str(id_paper)
    resp = requests_get_wrapper(search_api_abstract_url + searchQuery + fields)

    data = resp.json()["abstracts-retrieval-response"]["authors"]["author"]
    id_authors = [str(author["@auid"]) for author in data]
    scopus_authors_by_idpapers_cache[id_paper] = id_authors
    return id_authors


def get_ids_authors_by_id_paper(list_scopus_id_paper):
    """
    Returns a dictionary where the key is the paper ID and the value
    is a list of author IDs who wrote the paper.

    :param list_scopus_id_paper: Single ID string or list of ID strings.
    :returns: Dictionary mapping paper IDs to lists of author IDs.
    """
    list_scopus_id_paper = _ensure_list(list_scopus_id_paper)
    fields = "?field=dc:description,authors"
    authors_by_id_paper = {}

    for id_paper in list_scopus_id_paper:
        resp = requests_get_wrapper(search_api_abstract_url + str(id_paper) + fields)
        data = resp.json()["abstracts-retrieval-response"]["authors"]["author"]
        authors_by_id_paper[id_paper] = [str(author["@auid"]) for author in data]

    return authors_by_id_paper


def count_citations_by_id_paper(list_scopus_id_paper):
    """
    Returns a dictionary where the key is the paper ID and the value
    is the citation count.

    :param list_scopus_id_paper: Single ID string or list of ID strings.
    :returns: Dictionary mapping paper IDs to citation counts.
    """
    list_scopus_id_paper = _ensure_list(list_scopus_id_paper)
    fields = "?field=dc:description,citedby-count"
    cited_by_count = {}

    for id_paper in list_scopus_id_paper:
        resp = requests_get_wrapper(search_api_abstract_url + str(id_paper) + fields)
        data = resp.json()["abstracts-retrieval-response"]["coredata"]
        cited_by_count[id_paper] = int(data['citedby-count'])

    return cited_by_count


def check_years(min_year="", max_year=""):
    """
    Returns a Scopus year filter string, or None if the inputs are invalid.
    """
    if min_year and not min_year.isdigit():
        logger.warning("min_year must be a number")
        return None
    if max_year and not max_year.isdigit():
        logger.warning("max_year must be a number")
        return None
    if min_year and max_year and int(max_year) < int(min_year):
        logger.warning("max_year must be greater than min_year")
        return None

    parts = []
    if min_year:
        parts.append("AND (PUBYEAR > {})".format(int(min_year) - 1))
    if max_year:
        parts.append("AND (PUBYEAR < {})".format(int(max_year) + 1))
    return " ".join(parts)


def get_publications(author_id, strict=False):
    """Returns a list of publication IDs authored by the given author.
    If strict is True and the author_id has an alias, an Alias_Exception is raised."""

    author_id = str(author_id)

    if author_id in scopus_papers_by_authorid_noyear_cache:
        return scopus_papers_by_authorid_noyear_cache[author_id]

    try:
        author_attributes = author_info(author_id, strict=True)
    except Alias_Exception as e:
        if strict:
            raise
        author_id = e.alias
        if author_id in scopus_papers_by_authorid_noyear_cache:
            return scopus_papers_by_authorid_noyear_cache[author_id]
        author_attributes = author_info(author_id, strict=True)

    document_count = int(author_attributes['document-count'])
    iterations = math.ceil(document_count / 200.0)
    chunks = [0] + [(200 * i) + 1 for i in range(1, int(iterations) + 1)]

    id_papers = set()
    for chunk_start in chunks:
        fields = "&field=dc:identifier&count=200&start={}".format(chunk_start)
        searchQuery = "query=AU-ID({}) ".format(author_id)
        resp = requests_get_wrapper(search_api_scopus_url + searchQuery + fields)
        data = resp.json()['search-results']
        if data["opensearch:totalResults"] != '0':
            for entry in data['entry']:
                paperId = entry['dc:identifier'].split(':')[1]
                id_papers.add(str(paperId))

    id_papers = list(id_papers)
    scopus_papers_by_authorid_noyear_cache[author_id] = id_papers
    return id_papers


def get_papers(list_scopus_id_author, min_year="", max_year=""):
    """
    Returns a dictionary where the key is the author ID and the value
    is a set of paper IDs within the given time interval.

    :param list_scopus_id_author: Single ID string or list of ID strings.
    :param min_year: Start year filter (optional).
    :param max_year: End year filter (optional).
    :returns: Dictionary mapping author IDs to sets of paper IDs.
    """
    list_scopus_id_author = _ensure_list(list_scopus_id_author)
    filter_year = check_years(min_year, max_year)
    if filter_year is None:
        return None

    papers_by_author = {}
    year_key = min_year + "-" + max_year

    for id_author in list_scopus_id_author:
        if (id_author in scopus_papers_by_authorid_cache and
                year_key in scopus_papers_by_authorid_cache[id_author]):
            papers_by_author[id_author] = set(scopus_papers_by_authorid_cache[id_author][year_key])
        else:
            author_attributes = search_author(id_author)
            document_count = author_attributes[id_author]['document-count']
            iterations = math.ceil(document_count / 200.0)
            chunks = [0] + [(200 * i) + 1 for i in range(1, int(iterations) + 1)]

            id_papers = set()
            for chunk_start in chunks:
                fields = "&field=dc:identifier&count=200&start={}".format(chunk_start)
                searchQuery = "query=AU-ID({}) {}".format(id_author, filter_year)
                resp = requests_get_wrapper(search_api_scopus_url + searchQuery + fields)
                data = resp.json()['search-results']
                if data["opensearch:totalResults"] != '0':
                    for entry in data['entry']:
                        paperId = entry['dc:identifier'].split(':')[1]
                        id_papers.add(str(paperId))

            papers_by_author[id_author] = id_papers
            scopus_papers_by_authorid_cache.setdefault(id_author, {})[year_key] = id_papers

    return papers_by_author


def get_cache_papers_by_authorid():
    """Returns the cached papers-by-author-and-year dictionary."""
    return scopus_papers_by_authorid_cache


def find_author_scopus_id_by_name(firstName="", lastName=""):
    """Searches for an author scopus id given its name."""

    if lastName in scopus_author_scopus_id_by_name_cache:
        if firstName in scopus_author_scopus_id_by_name_cache[lastName]:
            return scopus_author_scopus_id_by_name_cache[lastName][firstName]

    searchQuery = "query="
    if firstName:
        searchQuery += "AUTHFIRST(%s)" % firstName
    if lastName:
        if firstName:
            searchQuery += " AND "
        searchQuery += "AUTHLASTNAME(%s)" % lastName

    fields = "&field=identifier"
    resp = requests_get_wrapper(search_api_author_url + searchQuery + fields)
    data = resp.json()['search-results']

    if data["opensearch:totalResults"] == '0':
        return None

    ids = [entry['dc:identifier'].split(':')[1] for entry in data['entry']]

    scopus_author_scopus_id_by_name_cache.setdefault(lastName, {})[firstName] = ids
    return ids


def get_author_affiliations(firstName="", lastName=""):
    """Searches for author affiliations given a name."""

    searchQuery = "query="
    if firstName:
        searchQuery += "AUTHFIRST(%s)" % firstName
    if lastName:
        if firstName:
            searchQuery += " AND "
        searchQuery += "AUTHLASTNAME(%s)" % lastName

    resp = requests_get_wrapper(search_api_author_url + searchQuery)
    data = resp.json()['search-results']

    if data["opensearch:totalResults"] == '0':
        return None

    affiliations = []
    for entry in data['entry']:
        if 'affiliation-current' in entry:
            affiliations.append(entry['affiliation-current'])

    return affiliations
