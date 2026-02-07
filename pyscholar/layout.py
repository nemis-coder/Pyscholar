import xml.etree.ElementTree as ET


def get_node_dict_layout_from_graphml_file(filename):
    """Reads a graphml file and extracts node attributes.
    Intended for layouts modified in Gephi."""
    D = {}
    tree = ET.parse(filename)
    root = tree.getroot()
    for v in root.iter("{http://graphml.graphdrawing.org/xmlns}node"):
        name = v.attrib['id']
        d = {ch.attrib['key']: ch.text for ch in v}
        D[name] = d
    return D


def apply_layout(H, D):
    for v in H.nodes():
        if v in D:
            for key in D[v]:
                H.nodes[v][key] = D[v][key]
