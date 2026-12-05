import time

from flask import Flask, request, redirect, session, render_template, url_for, jsonify, send_file
from datetime import datetime, timedelta
from dotenv import load_dotenv
from threading import Lock, Thread
import requests
import json
import os

from prc import gen_prc

VER = 'v2.1'


if not os.path.exists('.env'):
    token = input('TOKEN:').strip()
    chat_msg = input('CHAT_MSG_ID:').strip()
    chat_vds = input('CHAT_VDS_ID:').strip()
    with open('.env', 'w', encoding='utf-8') as file:
        file.write(f'TOKEN={token}\n'
                   f'CHAT_MSG_ID={chat_msg}\n'
                   f'CHAT_VDS_ID={chat_vds}')
    print(f'Создан файл .env')


load_dotenv(override=True)

TOKEN = os.environ["TOKEN"]
CHAT_MSG_ID = os.environ["CHAT_MSG_ID"]
CHAT_VDS_ID = os.environ["CHAT_VDS_ID"]

app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)
app.config['SESSION_REFRESH_EACH_REQUEST'] = True
trade_lock = Lock()
busy = False


with open('plates.json', 'r', encoding='utf-8') as file:
    Data = json.load(file)


def save_data():
    with open('plates.json', 'w', encoding="utf-8") as f:
        json.dump(Data, f, ensure_ascii=False, indent=2)


def escape_markdown_v2(text):
    special_chars = r'_[]()>#+-~=|{}.!\\'
    return ''.join(f'\\{c}' if c in special_chars else c for c in text)


@app.route("/")
def index():
    events = reversed(Data["events"])
    storage = []
    for i in Data["storage"]:
        storage.append(f'⌀{int(i):02} — {Data["storage"][i]} шт.')
    headers = ["Дата", "Время", "Оператор", "Событие", "⌀", "Ост."]
    username = session.get("username")
    if username:
        operator = Data["users"][username]
    else:
        operator = None
    return render_template("events.html",
                           username=operator,
                           events=events,
                           headers=headers,
                           storage=storage,
                           plates=Data["plates"],
                           rolls=Data["rolls"])


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form["username"]
        password = request.form["password"]
        if Data["auth"].get(username) == password:
            session["username"] = username
            session.permanent = True
            return redirect(url_for("index"))
        return render_template("login.html")
    return render_template("login.html")


def edit_msg(response):
    text = escape_markdown_v2(response["text"])
    message_id = response["msg_id"]
    chat = response["chat"]

    url = f"https://api.telegram.org/bot{TOKEN}/editMessageText"
    chat_id = CHAT_VDS_ID if chat == "srv" else CHAT_MSG_ID

    for _ in range(3):
        try:
            r = requests.post(
                url,
                data={
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "text": text,
                    "parse_mode": "MarkdownV2",
                },
                timeout=20,
            )
            data = r.json()

            if data.get("ok"):
                return

            retry_after = data.get("parameters", {}).get("retry_after")
            print(data)

            if retry_after:
                time.sleep(retry_after)
            else:
                time.sleep(5)

        except Exception as ex:
            print(ex)
            time.sleep(5)


@app.route("/edit_message", methods=["POST"])
def edit_message():
    response = request.get_json(silent=True)

    if response:
        Thread(
            target=edit_msg,
            args=(response,),
            daemon=True,
        ).start()

    return jsonify({"status": "ok"}), 200


@app.route("/send_message", methods=["POST"])
def send_message():
    response = request.get_json(silent=True)
    text = response["text"]
    text = escape_markdown_v2(text)
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        response = requests.post(
            url,
            data={
                "chat_id": CHAT_MSG_ID,
                "text": text,
                "parse_mode": "MarkdownV2",
            },
            timeout=10,
        )
    except Exception as ex:
        print(ex)
        return jsonify({"msg_id": False}), 200

    return jsonify({"msg_id": response.json()["result"]["message_id"]}), 200


@app.route("/logout")
def logout():
    session.pop("username", None)
    return redirect(url_for("index"))


@app.route("/send", methods=["POST"])
def send_plate():
    action = request.form["action"]
    roll = request.form["roll"]
    plate = request.form["plate"].split("№")[-1]
    if action == "Добавить":
        old_value = Data["storage"][plate]
        now_value = old_value + 10
        Data["storage"][plate] = now_value
        action = "+ 10 шт."
    else:
        old_value = Data["storage"][plate]
        now_value = old_value - 1
        Data["storage"][plate] = now_value
        action = f"({action[0]}) {roll}"
    username = session.get("username")
    if username:
        operator = Data["users"][username]
    else:
        operator = None

    # сохранение / отправка сообщения
    print(f"{action} | {roll} | {plate}")

    line = [
        str(datetime.now().strftime("%d.%m.%y")),
        str(datetime.now().strftime("%H:%M")),
        str(operator),
        str(action),
        str(plate),
        str(now_value)
    ]
    Data["events"].append(line)

    save_data()
    return redirect(url_for("index"))


@app.route("/wait_busy", methods=["GET"])
def check_busy():
    global busy
    with trade_lock:
        if busy:
            return {}, 409
        busy = True
    return send_file(os.path.join(app.root_path, "prc.json")), 200


@app.route("/prc_json")
def send_prc_json():
    return send_file("prc.json", as_attachment=False)


@app.route("/data_esb")
def send_esb_data():
    return send_file("data_esb.json", as_attachment=False)


@app.route("/prc_text")
def send_prc_text():
    return send_file("prc.txt", as_attachment=False)


@app.route("/flag_busy")
def set_busy():
    # Освободить место
    global busy
    with trade_lock:
        busy = False
        return {"status": 200}


@app.route("/receive_json", methods=["POST"])
def receive_json():
    response = request.get_json(silent=True)
    if not response:
        return jsonify({"error": "Invalid or missing JSON"}), 400

    data = response.get("data")
    if data is None:
        return jsonify({"error": "Invalid or missing JSON"}), 400

    filename = response.get("filename")
    if filename is None:
        return jsonify({"error": "Invalid or missing JSON"}), 400

    vds = response.get("vds")
    if vds is None:
        return jsonify({"error": "Invalid or missing JSON"}), 400

    print(f'Пришло сообщение от {vds}')

    with open(f'data/{vds}-{filename}.json', 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    gen_prc(data)

    # Освободить место
    global busy
    with trade_lock:
        busy = False

    return jsonify({"received": "ok"}), 200
