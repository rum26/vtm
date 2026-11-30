from flask import Flask, request, redirect, session, render_template, url_for, jsonify, send_file
from datetime import datetime, timedelta
from threading import Lock
import json
import os

from prc import gen_prc


VER = 'v1.7'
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
            return jsonify(status=1), 409
        busy = True
    return send_file(os.path.join(app.root_path, "prc.json")), 200


@app.route("/prc_json")
def send_prc_json():
    return send_file("prc.json", as_attachment=False)


@app.route("/prc_json_text")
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
