import sqlite3
from flask import Flask, render_template, request, redirect, url_for, session, send_file, flash
from datetime import datetime, timedelta
import pandas as pd
import functools
import os

app = Flask(__name__)
app.secret_key = 'starlink_internal_secure_key'
DB_PATH = 'database.db'

def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    conn.execute('CREATE TABLE IF NOT EXISTS staff (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL)')
    conn.execute('''CREATE TABLE IF NOT EXISTS attendance (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, 
                    staff_id INTEGER,
                    check_in TIMESTAMP, 
                    check_out TIMESTAMP, 
                    status INTEGER DEFAULT 0,
                    FOREIGN KEY (staff_id) REFERENCES staff (id))''')
    conn.execute('CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, password TEXT)')
    
    admin_exists = conn.execute('SELECT * FROM users WHERE username = "admin"').fetchone()
    if not admin_exists:
        conn.execute('INSERT INTO users (username, password) VALUES ("admin", "admin")')
    
    conn.commit()
    conn.close()

def login_required(f):
    @functools.wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        user = request.form['username']
        pw = request.form['password']
        conn = get_db_connection()
        acc = conn.execute('SELECT * FROM users WHERE username = ? AND password = ?', (user, pw)).fetchone()
        conn.close()
        if acc:
            session['user'] = user
            return redirect(url_for('index'))
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('user', None)
    return redirect(url_for('login'))

@app.route('/')
@login_required
def index():
    conn = get_db_connection()
    query = '''
        SELECT a.*, s.name FROM attendance a 
        JOIN staff s ON a.staff_id = s.id 
        WHERE date(a.check_in, 'localtime') = date('now', 'localtime')
        ORDER BY a.check_in DESC
    '''
    records = conn.execute(query).fetchall()
    staff_list = conn.execute('SELECT * FROM staff').fetchall()
    conn.close()
    return render_template('index.html', records=records, staff_list=staff_list)

@app.route('/check-in', methods=['POST'])
@login_required
def check_in():
    staff_id = request.form.get('staff_id')
    if staff_id:
        conn = get_db_connection()
        
        # LOGIC: Check if staff has already checked in today
        existing = conn.execute('''
            SELECT id FROM attendance 
            WHERE staff_id = ? AND date(check_in, 'localtime') = date('now', 'localtime')
        ''', (staff_id,)).fetchone()
        
        if existing:
            conn.close()
            # You can handle this with a flash message if your layout supports it
            return redirect(url_for('index'))
            
        conn.execute('INSERT INTO attendance (staff_id, check_in) VALUES (?, ?)', 
                     (staff_id, datetime.now()))
        conn.commit()
        conn.close()
    return redirect(url_for('index'))

@app.route('/check-out/<int:rid>')
@login_required
def check_out(rid):
    now = datetime.now()
    conn = get_db_connection()
    r = conn.execute('SELECT check_in FROM attendance WHERE id = ?', (rid,)).fetchone()
    
    if r:
        start_time = datetime.strptime(r['check_in'], '%Y-%m-%d %H:%M:%S.%f')
        duration = now - start_time
        status = 1 if duration >= timedelta(hours=2) else 0
        
        conn.execute('UPDATE attendance SET check_out = ?, status = ? WHERE id = ?', 
                     (now, status, rid))
        conn.commit()
    conn.close()
    return redirect(url_for('index'))

@app.route('/staff', methods=['GET', 'POST'])
@login_required
def manage_staff():
    conn = get_db_connection()
    if request.method == 'POST':
        name = request.form.get('name')
        if name:
            conn.execute('INSERT INTO staff (name) VALUES (?)', (name,))
            conn.commit()
    staff = conn.execute('SELECT * FROM staff').fetchall()
    conn.close()
    return render_template('staff.html', staff=staff)

@app.route('/delete-staff/<int:sid>', methods=['POST'])
@login_required
def delete_staff(sid):
    conn = get_db_connection()
    conn.execute('DELETE FROM attendance WHERE staff_id = ?', (sid,))
    conn.execute('DELETE FROM staff WHERE id = ?', (sid,))
    conn.commit()
    conn.close()
    return redirect(url_for('manage_staff'))

@app.route('/stats')
@login_required
def stats():
    conn = get_db_connection()
    weekly = conn.execute('''
        SELECT s.name, 
        SUM(CASE WHEN a.status = 1 THEN 1 ELSE 0 END) as present,
        SUM(CASE WHEN a.status = 0 THEN 1 ELSE 0 END) as absent
        FROM staff s 
        LEFT JOIN attendance a ON s.id = a.staff_id 
        WHERE a.check_in >= date('now', '-7 days') 
        GROUP BY s.id
    ''').fetchall()

    monthly = conn.execute('''
        SELECT s.name, 
        SUM(CASE WHEN a.status = 1 THEN 1 ELSE 0 END) as present,
        SUM(CASE WHEN a.status = 0 THEN 1 ELSE 0 END) as absent
        FROM staff s 
        LEFT JOIN attendance a ON s.id = a.staff_id 
        WHERE a.check_in >= date('now', '-30 days') 
        GROUP BY s.id
    ''').fetchall()
    conn.close()
    return render_template('stats.html', weekly=weekly, monthly=monthly)

@app.route('/export/<type>')
@login_required
def export(type):
    conn = get_db_connection()
    query = '''
        SELECT s.name as "Staff Name", 
        SUM(CASE WHEN a.status = 1 THEN 1 ELSE 0 END) as "Times Present",
        SUM(CASE WHEN a.status = 0 THEN 1 ELSE 0 END) as "Times Absent"
        FROM staff s 
        LEFT JOIN attendance a ON s.id = a.staff_id 
    '''
    if type == 'weekly':
        query += " WHERE a.check_in >= date('now', '-7 days')"
    elif type == 'monthly':
        query += " WHERE a.check_in >= date('now', '-30 days')"
    
    query += " GROUP BY s.id"
    
    df = pd.read_sql_query(query, conn)
    conn.close()
    
    fname = f"Starlink_{type}_Report.xlsx"
    df.to_excel(fname, index=False)
    return send_file(fname, as_attachment=True)

@app.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    if request.method == 'POST':
        new_u = request.form['username']
        new_p = request.form['password']
        conn = get_db_connection()
        conn.execute('UPDATE users SET username = ?, password = ? WHERE username = ?', 
                     (new_u, new_p, session['user']))
        conn.commit()
        conn.close()
        session['user'] = new_u
        return redirect(url_for('index'))
    return render_template('settings.html')

@app.route('/clear-attendance', methods=['POST'])
@login_required
def clear_attendance():
    conn = get_db_connection()
    conn.execute('DELETE FROM attendance')
    conn.commit()
    conn.close()
    return redirect(url_for('settings'))

@app.route('/help')
def help(): return render_template('help.html')

@app.route('/about')
def about(): return render_template('about.html')

if __name__ == '__main__':
    init_db()
    app.run(debug=True, host='0.0.0.0', port=5000)