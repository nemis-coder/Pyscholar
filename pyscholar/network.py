from . import scopus
import networkx
import pickle
import datetime
import dateutil.parser
import logging

logger = logging.getLogger(__name__)


def load(filename):
    with open(filename, "rb") as f:
        return pickle.load(f)


def save_graphml(G, filename):
    """Saves a network created by get_network to a graphml file."""
    edges = list(G.edges())
    if edges and 'papers' in G[edges[0][0]][edges[0][1]]:
        H = networkx.Graph()
        for u, v in edges:
            H.add_edge(u, v, weight=len(G[u][v]['papers']))
        G = H
    networkx.write_graphml(G, filename)


class CollaborationNetwork():
    def __init__(self, distance=0, core_ids=None):
        if core_ids is None:
            core_ids = []
        self.core_ids = core_ids
        self.paper_info = {}
        self.author_info = {}
        self.distance = distance
        self.network_computed = False
        self.computed_distance = -1
        self.nodes_by_distance = [set() for _ in range(self.distance + 2)]
        self.Q_by_distance = [[] for _ in range(self.distance + 2)]
        self.affiliation_info = {}
        self.extra_ids = {}
        self.authors_searched_for_extra_ids = set()
        self.current_paper = 0
        self.current_author = 0
        self.paper_ids_set = set()
        self.alias = {}

        for x in core_ids:
            if isinstance(x, list):
                for y in x:
                    self.author_info[str(y)] = False
                    self.alias[str(y)] = str(x[0])
                    self.Q_by_distance[0].append(str(y))
                    self.nodes_by_distance[0].add(str(y))
            else:
                self.author_info[str(x)] = False
                self.Q_by_distance[0].append(str(x))
                self.alias[str(x)] = str(x)
                self.nodes_by_distance[0].add(str(x))

    def copy_from_other(self, G):
        self.core_ids = G.core_ids
        self.paper_info = G.paper_info
        self.author_info = G.author_info
        self.distance = G.distance
        self.network_computed = G.network_computed
        self.computed_distance = G.computed_distance
        self.nodes_by_distance = G.nodes_by_distance
        self.Q_by_distance = G.Q_by_distance
        self.affiliation_info = G.affiliation_info
        self.extra_ids = G.extra_ids
        self.authors_searched_for_extra_ids = G.authors_searched_for_extra_ids
        self.current_author = G.current_author
        self.current_paper = G.current_paper
        self.paper_ids_set = G.paper_ids_set
        self.alias = G.alias

    def get_paper_info(self, parallel_download=True):
        papers_to_fetch = {pid for pid in self.paper_ids_set if pid not in self.paper_info}

        if parallel_download and papers_to_fetch:
            scopus.download_paper_info(list(papers_to_fetch))

        for paper_id in self.paper_ids_set:
            if paper_id not in self.paper_info:
                self.paper_info[paper_id] = scopus.paper_info(paper_id)

    def get_author_info(self, parallel_download=True, distance=0):
        Q = [x for x in self.author_info
             if not self.author_info[x] and self.get_distance(x) <= distance]

        if parallel_download:
            logger.info("Downloading author info")
            scopus.download_author_info(Q)

        logger.info("Adding author info")
        for x in Q:
            if not self.author_info[x]:
                try:
                    D = scopus.author_info(x, strict=True)
                    self.author_info[x] = D
                except scopus.Alias_Exception as e:
                    self.author_info[x] = None
                    root = self.get_alias(x)
                    logger.debug("Alias found for %s: %s", x, e.alias)

                    d = self.get_distance(x)

                    for y in e.alias:
                        if y not in self.author_info:
                            D = scopus.author_info(y, strict=True)
                            self.author_info[y] = D
                            self.nodes_by_distance[d].add(y)
                            if d <= self.distance:
                                self.Q_by_distance[d].append(y)
                                self.network_computed = False
                            if d == 0:
                                self.core_ids.append(y)
                                self.network_computed = False
                            self.alias[y] = root
                    if not self.author_info[root]:
                        self.author_info[root] = self.author_info[e.alias[0]].copy()

                except scopus.Scopus_Exception:
                    logger.error("Scopus Exception for author %s", x)
                except Exception:
                    logger.error("General Exception for author %s", x)

    def get_affiliation_info(self, parallel_download=True, distance=0):
        """Get affiliation info. get_author_info should be called first."""
        Q = set()
        for x in self.author_info:
            if self.get_distance(x) <= distance:
                s = self.author_info[x]['affiliation-id']
                if s and (s not in self.affiliation_info or self.affiliation_info[s] is None):
                    Q.add(s)
        Q = list(Q)

        if parallel_download:
            scopus.download_affiliation_info(Q, strict=False)

        for x in Q:
            try:
                self.affiliation_info[x] = scopus.affiliation_info(x, strict=True)
            except scopus.Scopus_Exception as e:
                logger.error("Scopus Exception for affiliation %s: %s", x, e)
                for y in self.author_info:
                    if self.get_distance(y) <= distance:
                        if self.author_info[y]['affiliation-id'] == x:
                            self.author_info[y]['affiliation-id'] = ''

    def save(self, file_name):
        with open(file_name, 'wb') as f:
            pickle.dump(self, f)

    def create_network(self, parallel_download=True):
        """Creates the collaboration network."""

        current_dist = 0
        for current_dist in range(self.distance + 2):
            if len(self.Q_by_distance[current_dist]) > 0:
                break

        while current_dist <= self.distance:
            if parallel_download:
                scopus.download_publications(self.Q_by_distance[current_dist])

            while len(self.Q_by_distance[current_dist]) > 0:
                logger.debug("current distance: %d", current_dist)
                author = self.Q_by_distance[current_dist][-1]
                logger.debug("current author: %s", author)
                papers = scopus.get_publications(author)

                if parallel_download:
                    scopus.download_authors_from_papers(papers)

                start_paper = self.current_paper
                for idx in range(start_paper, len(papers)):
                    self.current_paper = idx
                    paper_id = papers[idx]
                    logger.debug("current paper: %s", paper_id)
                    self.paper_ids_set.add(str(paper_id))
                    authors = scopus.get_authors_from_paper(str(paper_id))
                    for y in authors:
                        if y not in self.author_info:
                            self.author_info[y] = False
                            self.nodes_by_distance[current_dist + 1].add(y)
                            if current_dist < self.distance:
                                self.Q_by_distance[current_dist + 1].append(y)

                        if str(y) not in self.alias:
                            self.alias[str(y)] = str(y)

                self.Q_by_distance[current_dist].pop()
                self.current_paper = 0
            current_dist += 1
        self.network_computed = True

    def get_alias(self, x):
        if x not in self.alias:
            return None
        if self.alias[x] == x:
            return x
        # Cycle detection to prevent infinite recursion
        visited = {x}
        current = self.alias[x]
        while current not in visited:
            if current not in self.alias or self.alias[current] == current:
                return current
            visited.add(current)
            current = self.alias[current]
        return current

    def construct_first_publication_dict(self):
        """Constructs a dictionary mapping each author to their first publication date."""
        self.first_publication = {}

        for paper in self.paper_info:
            try:
                paper_date = dateutil.parser.parse(self.paper_info[paper]['date']).date()
            except ValueError as ex:
                logger.warning("Date parse error: %s", ex)
                paper_date = datetime.date.max

            for aid in self.paper_info[paper]['authors']:
                aid = self.get_alias(aid)
                if aid not in self.first_publication or self.first_publication[aid] > paper_date:
                    self.first_publication[aid] = paper_date

    def get_network(self, start_year=None, end_year=None, start_date=None, end_date=None,
                    label_function=None, distance=0, loops=False, author_filter=lambda x: True):
        """Returns a networkX graph with the given parameters."""

        if label_function is None:
            label_function = self.name_label

        if start_year is not None:
            start_date = datetime.date(int(start_year), 1, 1)
        if end_year is not None:
            end_date = datetime.date(int(end_year), 12, 31)
        if start_date is None:
            start_date = datetime.date.min
        if end_date is None:
            end_date = datetime.date.max

        H = networkx.Graph()
        author_dict = {}

        for x in self.author_info:
            alias = self.get_alias(x)
            if (alias not in author_dict and self.get_distance(alias) <= distance
                    and author_filter(alias)):
                author_dict[alias] = label_function(alias)

        distance_sets = [set(s) for s in self.nodes_by_distance]

        for x in author_dict:
            for i in range(min(len(distance_sets), distance + 1)):
                if x in distance_sets[i]:
                    H.add_node(author_dict[x])
                    break

        for paper_id in self.paper_info:
            try:
                paper_date = dateutil.parser.parse(self.paper_info[paper_id]['date']).date()
            except ValueError:
                paper_date = datetime.date.min

            if start_date <= paper_date <= end_date:
                paper_authors = self.paper_info[paper_id]['authors']
                for i in range(len(paper_authors)):
                    for j in range(i + 1, len(paper_authors)):
                        alias_i = self.get_alias(str(paper_authors[i]))
                        alias_j = self.get_alias(str(paper_authors[j]))

                        found_x = False
                        found_y = False

                        if alias_i is not None:
                            for dx in range(distance + 1):
                                if alias_i in self.nodes_by_distance[dx]:
                                    found_x = True
                                    break
                        if alias_j is not None:
                            for dy in range(distance + 1):
                                if alias_j in self.nodes_by_distance[dy]:
                                    found_y = True
                                    break

                        if found_x and found_y and author_filter(alias_i) and author_filter(alias_j):
                            x = author_dict[self.get_alias(str(paper_authors[i]))]
                            y = author_dict[self.get_alias(str(paper_authors[j]))]
                            if x != y or loops:
                                if H.has_edge(x, y):
                                    H[x][y]['weight'] += 1
                                else:
                                    H.add_edge(x, y, weight=1)

        return H

    def construct_affiliation_labels(self):
        self.affiliation_label_dict = {}
        for afid in self.affiliation_info:
            if afid and self.affiliation_info[afid] is not None:
                s = self.affiliation_info[afid]['affiliation-name'] + "."

                afp = self.parent_aff_id(afid)
                if afp is not None and afp in self.affiliation_info:
                    s += " \n" + self.affiliation_info[afp]['affiliation-name']

                self.affiliation_label_dict[afid] = s

    def affiliation_label(self, x):
        y = self.author_info[x]['affiliation-id']
        if y in self.affiliation_label_dict:
            return self.affiliation_label_dict[y]
        return "UNKNOWN AFFILIATION"

    def parent_aff_id(self, afid):
        if isinstance(self.affiliation_info[afid], dict):
            if 'coredata' in self.affiliation_info[afid]:
                return self.affiliation_info[afid]['coredata'].get('parent-affiliation-id')
        return None

    def download_parent_aff_info(self):
        Q = set()
        for afid in self.affiliation_info:
            x = self.parent_aff_id(afid)
            if x is not None and x not in self.affiliation_info:
                Q.add(x)

        for x in Q:
            try:
                self.affiliation_info[x] = scopus.affiliation_info(x, strict=True)
            except scopus.Scopus_Exception as e:
                logger.error("Scopus Exception for affiliation %s: %s", x, e)
                for y in self.author_info:
                    if self.author_info[y]['affiliation-id'] == x:
                        self.author_info[y]['affiliation-id'] = ''

    def construct_name_labels(self, first_name_first=False, distance=0):
        self.names = {}
        used_names = set()
        for x in self.author_info:
            if self.get_distance(x) <= distance:
                x = self.get_alias(x)
                if x not in self.names:
                    info = self.author_info[x]
                    if first_name_first:
                        parts = [info['name'] or '', info['surname'] or '']
                    else:
                        parts = [info['surname'] or '', info['name'] or '']
                    name = ' '.join(p for p in parts if p)

                    # Deduplicate names by appending a suffix
                    unique_name = name
                    counter = 2
                    while unique_name in used_names:
                        unique_name = "{}_{}".format(name, counter)
                        counter += 1

                    self.names[x] = unique_name
                    used_names.add(unique_name)

    def name_label(self, x):
        x = self.get_alias(x)
        return self.names[x]

    def country_label(self, x):
        country = self.author_info[x]["country"]
        if country is None:
            return "UNKNOWN COUNTRY"
        return country

    def get_network_by_ids(self, start_year=None, end_year=None, start_date=None,
                           end_date=None, distance=0, loops=False, author_filter=lambda x: True):
        return self.get_network(start_year=start_year, end_year=end_year, start_date=start_date,
                                end_date=end_date, label_function=self.get_alias, distance=distance,
                                loops=loops, author_filter=author_filter)

    def get_network_by_names(self, start_year=None, end_year=None, start_date=None,
                             end_date=None, distance=0, loops=False, author_filter=lambda x: True):
        return self.get_network(start_year=start_year, end_year=end_year, start_date=start_date,
                                end_date=end_date, label_function=self.name_label, distance=distance,
                                loops=loops, author_filter=author_filter)

    def get_network_by_affiliation(self, start_year=None, end_year=None, start_date=None,
                                   end_date=None, distance=0, loops=False, author_filter=lambda x: True):
        return self.get_network(start_year=start_year, end_year=end_year, start_date=start_date,
                                end_date=end_date, label_function=self.affiliation_label, distance=0,
                                loops=loops, author_filter=author_filter)

    def get_network_by_country(self, start_year=None, end_year=None, start_date=None,
                               end_date=None, loops=False, author_filter=lambda x: True):
        return self.get_network(start_year=start_year, end_year=end_year, start_date=start_date,
                                end_date=end_date, label_function=self.country_label, distance=0,
                                loops=loops, author_filter=author_filter)

    def get_network_by_dict(self, D, start_year=None, end_year=None, start_date=None,
                            end_date=None, loops=False, author_filter=lambda x: True):
        def f(aid):
            return D[self.get_alias(aid)]
        return self.get_network(start_year=start_year, end_year=end_year, start_date=start_date,
                                end_date=end_date, label_function=f, distance=0,
                                loops=loops, author_filter=author_filter)

    def first_publication_filter_funct(self, date=None, year=None):
        """Returns a filter function that keeps authors whose
        first publication is no later than the given date."""
        if not hasattr(self, "first_publication"):
            self.construct_first_publication_dict()
        if year is not None:
            date = datetime.date(int(year), 1, 1)
        if date is None:
            date = datetime.date.max

        def f(aid):
            aid = self.get_alias(aid)
            return self.first_publication[aid] <= date

        return f

    def get_info(self, parallel_download=True, distance=0):
        self.get_author_info(parallel_download=parallel_download, distance=distance)
        self.get_paper_info(parallel_download=parallel_download)
        self.get_affiliation_info(parallel_download=parallel_download, distance=distance)
        self.download_parent_aff_info()
        self.construct_name_labels(distance=distance)
        self.construct_affiliation_labels()

    def _get_id_from_internal_id(self, i):
        for x in self.author_info:
            if self.author_info[x]['internal_id'] == i:
                return x
        return None

    def show_authors(self, distance=0):
        N = {}
        for x in self.author_info:
            if any(x in self.nodes_by_distance[d] for d in range(distance + 1)):
                name = self.name_label(x)
                N.setdefault(name, []).append(x)

        for name in sorted(N.keys()):
            x = self.get_alias(N[name][0])
            print("{}.- {}".format(self.author_info[x]['internal_id'], name))
            print("Scopus_ids", N[name])
            print("")

    def merge_authors(self, i, j):
        """Merge author with internal_id i with author with internal_id j.
        j becomes an alias of i."""

        x = None
        y = None
        for author in self.author_info:
            if self.author_info[author]['internal_id'] == i:
                x = author
            if self.author_info[author]['internal_id'] == j:
                y = author
            if x is not None and y is not None:
                break

        x = self.get_alias(x)
        y = self.get_alias(y)

        if x == y:
            return None

        dx = self.get_distance(x)
        dy = self.get_distance(y)

        if dx < dy:
            self.nodes_by_distance[dy].discard(y)
            self.nodes_by_distance[dx].add(y)

        if dy < dx:
            self.nodes_by_distance[dx].discard(x)
            self.nodes_by_distance[dy].add(x)

        self.alias[x] = y

    def compute_possible_extra_ids(self):
        for author in list(self.author_info.keys()):
            if author not in self.authors_searched_for_extra_ids:
                alias = self.get_alias(author)
                if not isinstance(self.author_info[author], str):
                    author = alias
                first_name = self.author_info[author]['name']
                last_name = self.author_info[author]['surname']

                if first_name is not None and "(" in first_name:
                    idx = first_name.index("(")
                    first_name = first_name[:idx]

                lst_tmp = scopus.find_author_scopus_id_by_name(
                    firstName=first_name, lastName=last_name)
                lst = [x for x in (lst_tmp or []) if x not in self.author_info]

                if lst:
                    if alias not in self.extra_ids:
                        self.extra_ids[alias] = set()
                    self.extra_ids[alias].update(lst)

                self.authors_searched_for_extra_ids.add(author)

        for author in self.extra_ids:
            self.extra_ids[author] = list(self.extra_ids[author])

    def show_possible_extra_ids(self, distance=0):
        for author in self.extra_ids:
            if any(author in self.nodes_by_distance[dx] for dx in range(distance + 1)):
                name = self.names[author]
                alias = self.get_alias(author)
                print("")
                print("{}.-{}".format(self.author_info[alias]["internal_id"], name))
                print("Possible ids")
                for i, sid in enumerate(self.extra_ids[alias]):
                    print("{}.-{}".format(i, sid))

    def add_id(self, author_id):
        """Adds a new author_id. Rerun create_network and get_info afterwards."""
        for S in self.nodes_by_distance:
            S.discard(author_id)

        self.core_ids.append(author_id)
        self.nodes_by_distance[0].add(author_id)
        self.Q_by_distance[0].append(author_id)
        self.current_paper = 0
        self.current_author = 0
        self.network_computed = False
        self.author_info[author_id] = False
        self.alias[author_id] = str(author_id)

    def add_alias(self, author_id, alias_id):
        """Adds an alias to an author_id. Run create_network and get_info afterwards."""
        if alias_id in self.author_info:
            self.merge_authors(self.author_info[author_id]["internal_id"],
                               self.author_info[alias_id]["internal_id"])
            return None

        root = self.get_alias(author_id)
        d = self.get_distance(root)
        self.author_info[alias_id] = False
        self.alias[alias_id] = root
        self.Q_by_distance[d].append(alias_id)
        self.network_computed = False
        self.current_paper = 0
        self.current_author = 0

    def add_aliases(self, author_id, alias_list):
        for alias_id in alias_list:
            self.add_alias(author_id, alias_id)

    def add_new_id(self, internal_id, idx):
        """Adds the scopus_id stored in extra_ids with the given index."""
        author = None
        for a in self.author_info:
            if self.author_info[a]['internal_id'] == internal_id:
                author = a
                break

        author = self.get_alias(author)
        d = self.get_distance(author)

        scopus_id = self.extra_ids[author][idx]
        if scopus_id not in self.author_info:
            self.author_info[scopus_id] = False
            self.alias[scopus_id] = author
            if d <= self.distance:
                self.Q_by_distance[d].append(scopus_id)
                self.network_computed = False
                self.current_paper = 0

    def delete_id(self, aid):
        if aid in self.core_ids:
            self.core_ids.remove(aid)

        for d in range(len(self.nodes_by_distance)):
            self.nodes_by_distance[d].discard(aid)

        for d in range(len(self.Q_by_distance)):
            if aid in self.Q_by_distance[d]:
                self.Q_by_distance[d].remove(aid)

        self.author_info.pop(aid, None)
        self.alias.pop(aid, None)

    def replace_id(self, old_id, new_id):
        """Replace a mistaken core_id with the correct one."""
        for i in range(len(self.core_ids)):
            if self.core_ids[i] == old_id:
                self.core_ids[i] = new_id
            elif isinstance(self.core_ids[i], list) and old_id in self.core_ids[i]:
                self.core_ids[i][self.core_ids[i].index(old_id)] = new_id

        for S in self.nodes_by_distance:
            S.discard(old_id)

        for S in self.Q_by_distance:
            if old_id in S:
                S.remove(old_id)

        self.author_info.pop(old_id, None)

        self.nodes_by_distance[0].add(new_id)
        self.Q_by_distance[0].append(new_id)
        self.network_computed = False
        self.current_author = 0
        self.current_paper = 0

    def get_ids_with_missing_info(self):
        """Returns a list of author IDs whose info hasn't been fetched yet."""
        return [x for x in self.author_info if not self.author_info[x]]

    def set_author_info(self, author_id, affiliation_id=None, city=None, country=None,
                        name=None, document_count=None, surname=None):
        """Manually set author information. Use Unicode encoding for strings."""
        if not self.author_info[author_id]:
            self.author_info[author_id] = {}

        info = self.author_info[author_id]

        if "affiliation-id" not in info or affiliation_id is not None:
            if affiliation_id not in self.affiliation_info:
                self.affiliation_info[affiliation_id] = None
            info["affiliation_id"] = affiliation_id

        if "city" not in info or city is not None:
            info["city"] = city
        if "name" not in info or name is not None:
            info["name"] = name
        if "country" not in info or country is not None:
            info["country"] = country
        if "document-count" not in info or document_count is not None:
            info["document-count"] = document_count
        if "surname" not in info or surname is not None:
            info["surname"] = surname

    def compute_internal_ids(self):
        for i, x in enumerate(self.author_info, start=1):
            self.author_info[x]['internal_id'] = i

    def get_distance(self, aid):
        for i, node_set in enumerate(self.nodes_by_distance):
            if aid in node_set:
                return i
        return len(self.nodes_by_distance)
