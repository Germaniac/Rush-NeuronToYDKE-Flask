from flask import Flask, request, jsonify
from flask_cors import CORS

import requests
from requests.adapters import HTTPAdapter, Retry
from lxml import html
from yarl import URL
import json
import os
import base64
import sqlite3
import numpy as np

app = Flask(__name__)
CORS(app)

hashfile = 'versions.json'

def get_stored_hashes():
    if os.path.exists(hashfile):
        with open(hashfile, 'r') as file:
            return json.load(file)
    return {}

def save_hash(filename, hashvalue):
    hashes = get_stored_hashes()
    hashes[filename] = hashvalue
    with open(hashfile, 'w') as file:
        json.dump(hashes, file)

half2full = dict((i, i + 0xFEE0) for i in range(0x21, 0x7F))

def id2en(name, value, session):
    id = URL(value).query.get('cid')
    try:
        url = 'https://yugipedia.com/api.php?action=ask&query=[[Database%20ID::' + id + ']]&format=json'
        en = list(session.get(url, headers={'User-agent': 'Mozilla/5.0'}).json()['query']['results'].keys())[0]
    except:
        try:
            url = 'https://yugipedia.com/api.php?action=ask&query=[[Japanese%20base%20name::' + name.translate(half2full) + ']]%20AND%20[[Rush%20Duel%20status::%2B]]&format=json'
            en = list(session.get(url, headers={'User-agent': 'Mozilla/5.0'}).json()['query']['results'].keys())[0]
        except:
            en = name
    en = en.replace('(', '[').replace(')', ']')
    if en.endswith(' [Rush Duel]'):
        en = en[:-12]
    return en

def getid(copy, value, cur, precur, edoerror):
    try:
        id = cur.execute('SELECT id FROM texts WHERE LOWER(name)=LOWER(?)', (value,)).fetchone()[0]
    except:
        try:
            id = precur.execute('SELECT id FROM texts WHERE LOWER(name)=LOWER(?)', (value,)).fetchone()[0]
        except:
            try:
                id = cur.execute('SELECT id FROM texts WHERE LOWER(name)=LOWER(?)', (value+' (Rush)',)).fetchone()[0]
            except:
                try:
                    id = precur.execute('SELECT id FROM texts WHERE LOWER(name)=LOWER(?)', (value+' (Rush)',)).fetchone()[0]
                except:
                    edoerror += [copy + 'x ' + value]
    try:
        return id
    except:
        return 0

@app.route('/convert', methods=['POST'])
def convert():
    url = request.json.get('url')
    english_names = request.json.get('english_names', True)
    ydke_flag = request.json.get('ydke', False)

    session = requests.Session()
    retries = Retry(total=10, backoff_factor=0.1, status_forcelist=[500, 502, 503, 504])
    session.mount('http://', HTTPAdapter(max_retries=retries))
    session.mount('https://', HTTPAdapter(max_retries=retries))

    page = session.get(url)
    tree = html.fromstring(page.content)

    if english_names or ydke_flag:
        def extract_ids(section):
            ids = tree.xpath(f'//table[@id="{section}"]//input[@class="link_value"]/@value')
            return [i.strip() for i in ids]

        idmon = extract_ids("monster_list")
        idspell = extract_ids("spell_list")
        idtrap = extract_ids("trap_list")
        idextra = extract_ids("extra_list")
        idside = extract_ids("side_list")

    def extract_cards(section):
        names = tree.xpath(f'//table[@id="{section}"]//div[@class="icon"]/span/text()')
        copies = tree.xpath(f'//table[@id="{section}"]//td[@class="num"]/span/text()')
        return [n.strip() for n in names], [c.strip() for c in copies]

    mon, moncopy = extract_cards("monster_list")
    spell, spellcopy = extract_cards("spell_list")
    trap, trapcopy = extract_cards("trap_list")
    extra, extracopy = extract_cards("extra_list")
    side, sidecopy = extract_cards("side_list")

    if english_names or ydke_flag:
        mon = [id2en(mon[i], idmon[i], session) for i in range(len(mon))]
        spell = [id2en(spell[i], idspell[i], session) for i in range(len(spell))]
        trap = [id2en(trap[i], idtrap[i], session) for i in range(len(trap))]
        extra = [id2en(extra[i], idextra[i], session) for i in range(len(extra))]
        side = [id2en(side[i], idside[i], session) for i in range(len(side))]

    decklist = {
        "Main Deck": [[moncopy[i], mon[i]] for i in range(len(mon))] +
                     [[spellcopy[i], spell[i]] for i in range(len(spell))] +
                     [[trapcopy[i], trap[i]] for i in range(len(trap))],
        "Extra Deck": [[extracopy[i], extra[i]] for i in range(len(extra))],
        "Side Deck": [[sidecopy[i], side[i]] for i in range(len(side))]
    }

    if not ydke_flag:
        text_output = ""
        for deck in ["Main Deck", "Extra Deck", "Side Deck"]:
            section = decklist[deck]
            count = sum(int(card[0]) for card in section)
            lines = "\n".join([f"{card[0]}x {card[1]}" for card in section])
            text_output += f"{deck} ({count}):\n{lines}\n\n"
        return jsonify({"result": text_output[:-2]})

    else:
        api_urls = {
            'cards-rush.cdb': 'https://api.github.com/repos/ProjectIgnis/BabelCDB/contents/cards-rush.cdb',
            'prerelease-cards-rush.cdb': 'https://api.github.com/repos/ProjectIgnis/BabelCDB/contents/prerelease-cards-rush.cdb'
        }
        for filename, api_url in api_urls.items():
            res = session.get(api_url)
            if res.status_code == 200:
                metadata = res.json()
                remote_sha = metadata.get('sha')
                download_url = metadata.get('download_url')
                stored_hashes = get_stored_hashes()
                if not os.path.exists(filename) or stored_hashes.get(filename) != remote_sha:
                    file_res = session.get(download_url)
                    with open(filename, 'wb') as f:
                        f.write(file_res.content)
                    save_hash(filename, remote_sha)

        sql = sqlite3.connect('cards-rush.cdb')
        presql = sqlite3.connect('prerelease-cards-rush.cdb')
        cur = sql.cursor()
        precur = presql.cursor()

        cardids = {k: [] for k in decklist}
        edoerror = []
        for section in cardids:
            for card in decklist[section]:
                cardids[section] += [getid(card[0], card[1], cur, precur, edoerror)] * int(card[0])

        sql.close()
        presql.close()
        main = np.array(cardids['Main Deck'], dtype=np.uint32)
        extra = np.array(cardids['Extra Deck'], dtype=np.uint32)
        side = np.array(cardids['Side Deck'], dtype=np.uint32)

        ydke = "ydke://"
        ydke += base64.b64encode(main).decode() + "!"
        ydke += base64.b64encode(extra).decode() + "!"
        ydke += base64.b64encode(side).decode() + "!"
        if edoerror != []:
            ydke += '\n\nFailed to find EdoPro ID(s) for:'
            for iderror in edoerror:
                ydke += '\n'+iderror
        return jsonify({"result": ydke})

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
