from flask import Flask, request, jsonify, render_template, redirect, url_for
import boto3
import pymysql
import os
from dotenv import load_dotenv
from werkzeug.utils import secure_filename
from datetime import datetime

# Load environment variables
load_dotenv()

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # Max upload 16MB

# ─── AWS S3 CONFIG ───────────────────────────────────────────
s3_client = boto3.client(
    's3',
    aws_access_key_id=os.getenv('AWS_ACCESS_KEY_ID'),
    aws_secret_access_key=os.getenv('AWS_SECRET_ACCESS_KEY'),
    region_name=os.getenv('AWS_REGION')
)
BUCKET_NAME = os.getenv('S3_BUCKET_NAME')
REGION      = os.getenv('AWS_REGION')

# ─── DATABASE CONNECTION ─────────────────────────────────────
def get_db():
    return pymysql.connect(
        host=os.getenv('DB_HOST'),
        user=os.getenv('DB_USER'),
        password=os.getenv('DB_PASSWORD'),
        database=os.getenv('DB_NAME'),
        cursorclass=pymysql.cursors.DictCursor
    )

# ─── INIT DATABASE (buat tabel jika belum ada) ───────────────
def init_db():
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS files (
                id          INT AUTO_INCREMENT PRIMARY KEY,
                file_name   VARCHAR(255)  NOT NULL,
                file_url    TEXT          NOT NULL,
                file_size   VARCHAR(50)   NOT NULL,
                file_type   VARCHAR(100),
                upload_date DATETIME      DEFAULT CURRENT_TIMESTAMP
            )
        """)
    conn.commit()
    conn.close()
    print("✅ Database initialized!")

# ─── ROUTES ──────────────────────────────────────────────────

# Halaman utama → list semua file
@app.route('/')
def index():
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute("SELECT * FROM files ORDER BY upload_date DESC")
        files = cursor.fetchall()
    conn.close()
    return render_template('index.html', files=files)

# Halaman upload
@app.route('/upload', methods=['GET'])
def upload_page():
    return render_template('upload.html')

# Proses upload file
@app.route('/upload', methods=['POST'])
def upload_file():
    if 'file' not in request.files:
        return jsonify({'error': 'No file part'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'No file selected'}), 400

    # Amankan nama file
    filename = secure_filename(file.filename)
    # Tambah timestamp agar nama unik
    unique_filename = f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{filename}"

    # Hitung ukuran file
    file.seek(0, 2)  # pindah ke akhir file
    file_size_bytes = file.tell()
    file.seek(0)     # balik ke awal

    # Format ukuran file
    if file_size_bytes < 1024:
        file_size = f"{file_size_bytes} B"
    elif file_size_bytes < 1024 * 1024:
        file_size = f"{file_size_bytes / 1024:.1f} KB"
    else:
        file_size = f"{file_size_bytes / (1024*1024):.1f} MB"

    try:
        # Upload ke S3
        s3_client.upload_fileobj(
            file,
            BUCKET_NAME,
            unique_filename,
            ExtraArgs={'ContentType': file.content_type}
        )

        # Buat URL publik S3
        file_url = f"https://{BUCKET_NAME}.s3.{REGION}.amazonaws.com/{unique_filename}"

        # Simpan metadata ke RDS
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute(
                """INSERT INTO files (file_name, file_url, file_size, file_type)
                   VALUES (%s, %s, %s, %s)""",
                (filename, file_url, file_size, file.content_type)
            )
        conn.commit()
        conn.close()

        return redirect(url_for('index'))

    except Exception as e:
        return jsonify({'error': str(e)}), 500

# Download file → redirect ke S3 URL
@app.route('/download/<int:file_id>')
def download_file(file_id):
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute("SELECT * FROM files WHERE id = %s", (file_id,))
        file = cursor.fetchone()
    conn.close()

    if not file:
        return jsonify({'error': 'File not found'}), 404

    return redirect(file['file_url'])

# Hapus file dari S3 dan RDS
@app.route('/delete/<int:file_id>', methods=['POST'])
def delete_file(file_id):
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute("SELECT * FROM files WHERE id = %s", (file_id,))
        file = cursor.fetchone()

    if not file:
        conn.close()
        return jsonify({'error': 'File not found'}), 404

    try:
        # Ambil nama file dari URL
        s3_key = file['file_url'].split(f"{BUCKET_NAME}.s3.{REGION}.amazonaws.com/")[1]

        # Hapus dari S3
        s3_client.delete_object(Bucket=BUCKET_NAME, Key=s3_key)

        # Hapus dari RDS
        with conn.cursor() as cursor:
            cursor.execute("DELETE FROM files WHERE id = %s", (file_id,))
        conn.commit()
        conn.close()

        return redirect(url_for('index'))

    except Exception as e:
        conn.close()
        return jsonify({'error': str(e)}), 500

# ─── RUN ─────────────────────────────────────────────────────
if __name__ == '__main__':
    init_db()
    app.run(debug=True, host='0.0.0.0', port=5000)