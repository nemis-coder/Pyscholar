import os
import configparser

# Check if .pyscholar exists and create it if necessary
pyscholarDir = os.path.join(os.path.expanduser("~"), ".pyscholar")
if not os.path.exists(pyscholarDir):
    os.makedirs(pyscholarDir)

# Same for .pyscholar/keys.cfg
keys_path = os.path.join(pyscholarDir, "keys.cfg")
if not os.path.exists(keys_path):
    keysParser = configparser.ConfigParser()
    keysParser.add_section("Keys")
    keysParser.set('Keys', 'Scopus', "")
    with open(keys_path, 'w') as keysFile:
        keysParser.write(keysFile)

from . import scopus
from . import network
from . import layout
