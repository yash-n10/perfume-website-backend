import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Generator
from fastapi import HTTPException
try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None


from app.config import settings

SQLITE_DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "local_app.db")
MOHERA_PRICE_MIGRATION = "2026-12-23-set-mohera-product-prices"
MOHERA_COMBO_MIGRATION = "2026-12-23-add-mohera-discovery-combo"
DEVINOIRE_PRICE_MIGRATION = "2026-12-23-set-devinoire-product-prices"
_POSTGRES_SCHEMA_READY = False
_POSTGRES_SCHEMA_LOCK = threading.Lock()


def init_sqlite_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            email_verified_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS email_otps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            otp_hash TEXT NOT NULL,
            expires_at TIMESTAMP NOT NULL,
            verified_at TIMESTAMP,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS enquiries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT NOT NULL,
            enquiry TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'new',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    enquiry_columns = {
        row[1] for row in conn.execute("PRAGMA table_info(enquiries)").fetchall()
    }
    if "updated_at" not in enquiry_columns:
        conn.execute("ALTER TABLE enquiries ADD COLUMN updated_at TIMESTAMP")
    conn.execute(
        "UPDATE enquiries SET updated_at = created_at WHERE updated_at IS NULL"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS admins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'admin',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_name TEXT NOT NULL,
            price REAL NOT NULL DEFAULT 0.00,
            selling_price REAL NOT NULL DEFAULT 0.00,
            category TEXT NOT NULL DEFAULT 'other',
            image TEXT,
            description TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            add_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    product_columns = {
        row[1] for row in conn.execute("PRAGMA table_info(products)").fetchall()
    }
    if "selling_price" not in product_columns:
        conn.execute("ALTER TABLE products ADD COLUMN selling_price REAL")
    if "category" not in product_columns:
        conn.execute("ALTER TABLE products ADD COLUMN category TEXT NOT NULL DEFAULT 'other'")
    conn.execute(
        "UPDATE products SET selling_price = price WHERE selling_price IS NULL"
    )
    conn.execute(
        """
        UPDATE products
        SET category = CASE
            WHEN lower(product_name) LIKE 'mohera discovery combo%%' THEN 'combo'
            WHEN lower(product_name) IN ('mohera belle', 'mohera elan') THEN 'female'
            WHEN lower(product_name) IN ('mohera drive', 'mohera titan') THEN 'male'
            WHEN lower(product_name) = 'mohera luna' THEN 'upcoming'
            WHEN lower(product_name) LIKE 'devinoire %%' THEN 'devinoire'
            ELSE category
        END
        WHERE category = 'other'
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS app_migrations (
            migration_name TEXT PRIMARY KEY,
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS order_head (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id),
            customer_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            email TEXT NOT NULL,
            address TEXT NOT NULL,
            order_type TEXT NOT NULL DEFAULT 'online',
            total_price REAL NOT NULL DEFAULT 0.00,
            delivery_method TEXT NOT NULL DEFAULT 'standard',
            delivery_charge REAL NOT NULL DEFAULT 0.00,
            payment_mode TEXT NOT NULL,
            payment_status TEXT NOT NULL DEFAULT 'pending',
            paid_status INTEGER NOT NULL DEFAULT 0,
            order_datetime TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS order_details (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES order_head(id) ON DELETE CASCADE,
            product_id INTEGER REFERENCES products(id),
            product_name TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1,
            unit_price REAL NOT NULL,
            total_price REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cart_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            quantity INTEGER NOT NULL DEFAULT 1,
            added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, product_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_addresses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            label TEXT NOT NULL DEFAULT 'Home',
            full_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            address_line1 TEXT NOT NULL,
            address_line2 TEXT,
            city TEXT NOT NULL,
            state TEXT NOT NULL,
            pincode TEXT NOT NULL,
            is_default INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS order_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES order_head(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            product_id INTEGER REFERENCES products(id),
            product_name TEXT,
            rating INTEGER NOT NULL CHECK (rating >= 1 AND rating <= 5),
            review_title TEXT,
            comment TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    # Check if user_id exists in order_head
    try:
        conn.execute("ALTER TABLE order_head ADD COLUMN user_id INTEGER REFERENCES users(id)")
    except Exception:
        pass
    try:
        conn.execute(
            "ALTER TABLE order_head ADD COLUMN delivery_method TEXT NOT NULL DEFAULT 'standard'"
        )
    except Exception:
        pass
    try:
        conn.execute(
            "ALTER TABLE order_head ADD COLUMN delivery_charge REAL NOT NULL DEFAULT 0.00"
        )
    except Exception:
        pass
    # Check if product_id exists in order_details
    try:
        conn.execute("ALTER TABLE order_details ADD COLUMN product_id INTEGER REFERENCES products(id)")
    except Exception:
        pass
    # Seed initial admin if it doesn't exist
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM admins WHERE lower(username) = 'admin'")
    if not cursor.fetchone():
        try:
            from app.security import hash_password
            admin_hash = hash_password("Yash#1008")
        except Exception:
            import hashlib
            admin_hash = hashlib.sha256("Yash#1008".encode()).hexdigest()
        conn.execute(
            "INSERT INTO admins (username, password_hash, role) VALUES ('admin', ?, 'admin')",
            (admin_hash,),
        )
    # Seed initial products if none exist
    cursor.execute("SELECT COUNT(*) FROM products")
    count_row = cursor.fetchone()
    if count_row and count_row[0] == 0:
        default_products = [
            ("Mohera Belle", 1100.00, 990.00, "/products/belle_poster.jpeg", "Grace captured in every drop. Designed for the effortlessly elegant woman.", "active"),
            ("Mohera Elan", 1100.00, 990.00, "/products/elan_poster.jpeg", "Vivacious. Bold. Unapologetically you. High-energy fragrance.", "active"),
            ("Mohera Drive", 1100.00, 990.00, "/products/drive_poster.jpeg", "Fuel your ambition. Built for the modern man with relentless momentum.", "active"),
            ("Mohera Titan", 1100.00, 990.00, "/products/titan_poster.jpeg", "A presence carved in strength. Rich cedar, dark leather, and subtle warm spices.", "active"),
            ("Mohera Luna", 1100.00, 990.00, "/products/luna_poster.jpeg", "Grace and allure for unforgettable evenings. Luminous, ethereal top notes.", "active"),
            ("Devinoire Aphira", 1259.00, 1259.00, "/products/devinoire/aphira.jpeg", "Devinoire luxury fragrance collection - Aphira.", "active"),
            ("Devinoire Ares", 1259.00, 1259.00, "/products/devinoire/ares.jpeg", "Devinoire luxury fragrance collection - Ares.", "active"),
            ("Devinoire Athena", 1259.00, 1259.00, "/products/devinoire/athena.jpeg", "Devinoire luxury fragrance collection - Athena.", "active"),
            ("Devinoire Hades", 1259.00, 1259.00, "/products/devinoire/hades.jpeg", "Devinoire luxury fragrance collection - Hades.", "active"),
            ("Devinoire Hera", 1259.00, 1259.00, "/products/devinoire/hera.jpeg", "Devinoire luxury fragrance collection - Hera.", "active"),
            ("Devinoire Nereus", 1259.00, 1259.00, "/products/devinoire/nereus.jpeg", "Devinoire luxury fragrance collection - Nereus.", "active"),
            ("Devinoire Orion", 1259.00, 1259.00, "/products/devinoire/orion.jpeg", "Devinoire luxury fragrance collection - Orion.", "active"),
            ("Devinoire Sephora", 1259.00, 1259.00, "/products/devinoire/sephora.jpeg", "Devinoire luxury fragrance collection - Sephora.", "active"),
        ]
        for prod in default_products:
            conn.execute(
                "INSERT INTO products (product_name, price, selling_price, image, description, status) VALUES (?, ?, ?, ?, ?, ?)",
                prod,
            )

    migration_applied = conn.execute(
        "SELECT 1 FROM app_migrations WHERE migration_name = ?",
        (MOHERA_PRICE_MIGRATION,),
    ).fetchone()
    if not migration_applied:
        conn.execute(
            "UPDATE products SET price = ?, selling_price = ? "
            "WHERE substr(lower(product_name), 1, 7) = 'mohera '",
            (1100.00, 990.00),
        )
        conn.execute(
            "INSERT INTO app_migrations (migration_name) VALUES (?)",
            (MOHERA_PRICE_MIGRATION,),
        )

    devinoire_migration_applied = conn.execute(
        "SELECT 1 FROM app_migrations WHERE migration_name = ?",
        (DEVINOIRE_PRICE_MIGRATION,),
    ).fetchone()
    if not devinoire_migration_applied:
        conn.execute(
            "UPDATE products SET price = ?, selling_price = ? "
            "WHERE lower(product_name) LIKE 'devinoire %'",
            (1259.00, 1259.00),
        )
        conn.execute(
            "INSERT INTO app_migrations (migration_name) VALUES (?)",
            (DEVINOIRE_PRICE_MIGRATION,),
        )

    combo_migration_applied = conn.execute(
        "SELECT 1 FROM app_migrations WHERE migration_name = ?",
        (MOHERA_COMBO_MIGRATION,),
    ).fetchone()
    if not combo_migration_applied:
        combo = conn.execute(
            "SELECT id FROM products WHERE lower(product_name) = lower(?)",
            ("Mohera Discovery Combo (4 × 8 ml)",),
        ).fetchone()
        combo_values = (
            800.00,
            750.00,
            "combo",
            "/products/pack_main_image.png",
            "The Mohera Discovery Combo brings together Elan, Belle, Titan, and Drive in four travel-ready 8 ml spray vials—built for shifting moods, climates, and occasions without committing to a single bottle. From bright citrus and crisp florals to warm spices and deep woods, each vial delivers the full character of the house in a format made for carry-ons, desk drawers, and gifting.",
            "active",
        )
        if combo:
            conn.execute(
                "UPDATE products SET price = ?, selling_price = ?, category = ?, image = ?, description = ?, status = ? WHERE id = ?",
                (*combo_values, combo["id"]),
            )
        else:
            conn.execute(
                "INSERT INTO products (product_name, price, selling_price, category, image, description, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("Mohera Discovery Combo (4 × 8 ml)", *combo_values),
            )
        conn.execute(
            "INSERT INTO app_migrations (migration_name) VALUES (?)",
            (MOHERA_COMBO_MIGRATION,),
        )

    conn.commit()


class SQLiteCursorWrapper:
    def __init__(self, cursor: sqlite3.Cursor):
        self._cursor = cursor

    def fetchone(self) -> dict | None:
        row = self._cursor.fetchone()
        if row is None:
            return None
        return dict(row)

    def fetchall(self) -> list[dict]:
        return [dict(row) for row in self._cursor.fetchall()]

    def __iter__(self):
        for row in self._cursor:
            yield dict(row)


class SQLiteConnectionWrapper:
    """A wrapper around sqlite3.Connection to provide a psycopg-like dictionary cursor interface."""
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self._conn.row_factory = sqlite3.Row

    def execute(self, sql: str, params: tuple | list = ()):
        converted_sql = sql.replace("%s", "?")
        converted_sql = converted_sql.replace("FOR UPDATE", "")
        # Handle interval conversion if any
        converted_sql = converted_sql.replace("INTERVAL '1 hour'", "'-1 hour'")
        converted_sql = converted_sql.replace("INTERVAL '15 minutes'", "'-15 minutes'")
        converted_sql = converted_sql.replace("NOW()", "CURRENT_TIMESTAMP")
        cursor = self._conn.cursor()
        cursor.execute(converted_sql, params)
        return SQLiteCursorWrapper(cursor)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()



from urllib.parse import urlparse
import dns.resolver


def _resolve_host_ip(hostname: str) -> str | None:
    try:
        import socket
        return socket.gethostbyname(hostname)
    except Exception:
        pass

    try:
        resolver = dns.resolver.Resolver()
        resolver.nameservers = ["8.8.8.8", "1.1.1.1"]
        resolver.lifetime = 5
        answers = resolver.resolve(hostname, "A")
        if answers:
            return answers[0].to_text()
    except Exception:
        pass
    return None


@contextmanager
def get_connection() -> Generator:
    global _POSTGRES_SCHEMA_READY

    # Use SQLite if database_url is empty, starts with sqlite, or live DB is bypassed
    if not settings.database_url or settings.database_url.startswith("sqlite"):
        conn = sqlite3.connect(SQLITE_DB_PATH, detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES)
        init_sqlite_db(conn)
        wrapped = SQLiteConnectionWrapper(conn)
        try:
            yield wrapped
            wrapped.commit()
        except Exception:
            wrapped.rollback()
            raise
        finally:
            wrapped.close()
        return

    if not psycopg:
        raise HTTPException(
            status_code=503,
            detail="psycopg is not installed to connect to PostgreSQL. Install psycopg or unset DATABASE_URL to use local DB."
        )

    schema_lock_acquired = False
    try:
        parsed = urlparse(settings.database_url)
        connect_kwargs = {
            "row_factory": dict_row,
            "connect_timeout": 10,
        }
        if parsed.hostname:
            resolved_ip = _resolve_host_ip(parsed.hostname)
            if resolved_ip:
                connect_kwargs["hostaddr"] = resolved_ip

        with psycopg.connect(
            settings.database_url,
            **connect_kwargs,
        ) as connection:
            if _POSTGRES_SCHEMA_READY:
                yield connection
                return

            _POSTGRES_SCHEMA_LOCK.acquire()
            schema_lock_acquired = True
            if _POSTGRES_SCHEMA_READY:
                _POSTGRES_SCHEMA_LOCK.release()
                schema_lock_acquired = False
                yield connection
                return

            # Ensure schema and initial admin exist in PostgreSQL
            try:
                with connection.cursor() as cur:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS admins (
                            id BIGSERIAL PRIMARY KEY,
                            username VARCHAR(100) NOT NULL UNIQUE,
                            password_hash VARCHAR(255) NOT NULL,
                            role VARCHAR(50) NOT NULL DEFAULT 'admin',
                            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                        );

                        CREATE TABLE IF NOT EXISTS products (
                            id SERIAL PRIMARY KEY,
                            product_name VARCHAR(255) NOT NULL,
                            price NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
                            selling_price NUMERIC(10, 2),
                            category VARCHAR(50) NOT NULL DEFAULT 'other',
                            image VARCHAR(500),
                            description TEXT,
                            status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
                            add_time TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                        );

                        CREATE TABLE IF NOT EXISTS app_migrations (
                            migration_name VARCHAR(255) PRIMARY KEY,
                            applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                        );

                        ALTER TABLE IF EXISTS enquiries
                            ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP;

                        CREATE TABLE IF NOT EXISTS order_head (
                            id SERIAL PRIMARY KEY,
                            customer_name VARCHAR(255) NOT NULL,
                            phone VARCHAR(50) NOT NULL,
                            email VARCHAR(255) NOT NULL,
                            address TEXT NOT NULL,
                            order_type VARCHAR(50) NOT NULL DEFAULT 'online',
                            total_price NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
                            delivery_method VARCHAR(20) NOT NULL DEFAULT 'standard',
                            delivery_charge NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
                            payment_mode VARCHAR(50) NOT NULL,
                            payment_status VARCHAR(50) NOT NULL DEFAULT 'pending',
                            paid_status INT NOT NULL DEFAULT 0,
                            order_datetime TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                        );

                        CREATE TABLE IF NOT EXISTS order_details (
                            id SERIAL PRIMARY KEY,
                            order_id INT NOT NULL REFERENCES order_head(id) ON DELETE CASCADE,
                            product_id INT REFERENCES products(id),
                            product_name VARCHAR(255) NOT NULL,
                            quantity INT NOT NULL DEFAULT 1,
                            unit_price NUMERIC(10, 2) NOT NULL,
                            total_price NUMERIC(10, 2) NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS cart_items (
                            id SERIAL PRIMARY KEY,
                            user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                            product_id INT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
                            quantity INT NOT NULL DEFAULT 1,
                            added_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                            UNIQUE(user_id, product_id)
                        );

                        CREATE TABLE IF NOT EXISTS user_addresses (
                            id SERIAL PRIMARY KEY,
                            user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                            label VARCHAR(50) NOT NULL DEFAULT 'Home',
                            full_name VARCHAR(160) NOT NULL,
                            phone VARCHAR(50) NOT NULL,
                            address_line1 VARCHAR(255) NOT NULL,
                            address_line2 VARCHAR(255),
                            city VARCHAR(100) NOT NULL,
                            state VARCHAR(100) NOT NULL,
                            pincode VARCHAR(20) NOT NULL,
                            is_default BOOLEAN NOT NULL DEFAULT FALSE,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                        );

                        CREATE TABLE IF NOT EXISTS order_reviews (
                            id SERIAL PRIMARY KEY,
                            order_id INT NOT NULL REFERENCES order_head(id) ON DELETE CASCADE,
                            user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                            product_id INT REFERENCES products(id),
                            product_name VARCHAR(255),
                            rating INT NOT NULL CHECK (rating >= 1 AND rating <= 5),
                            review_title VARCHAR(255),
                            comment TEXT NOT NULL,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                        );

                        ALTER TABLE order_head ADD COLUMN IF NOT EXISTS user_id INT REFERENCES users(id);
                        ALTER TABLE order_head ADD COLUMN IF NOT EXISTS delivery_method VARCHAR(20) NOT NULL DEFAULT 'standard';
                        ALTER TABLE order_head ADD COLUMN IF NOT EXISTS delivery_charge NUMERIC(10, 2) NOT NULL DEFAULT 0.00;
                        ALTER TABLE order_details ADD COLUMN IF NOT EXISTS product_id INT REFERENCES products(id);
                        ALTER TABLE products ADD COLUMN IF NOT EXISTS selling_price NUMERIC(10, 2);
                        ALTER TABLE products ADD COLUMN IF NOT EXISTS category VARCHAR(50) NOT NULL DEFAULT 'other';
                        """
                    )
                    cur.execute(
                        "UPDATE products SET selling_price = price WHERE selling_price IS NULL;"
                    )
                    cur.execute(
                        """
                        UPDATE products
                        SET category = CASE
                            WHEN lower(product_name) LIKE 'mohera discovery combo%' THEN 'combo'
                            WHEN lower(product_name) IN ('mohera belle', 'mohera elan') THEN 'female'
                            WHEN lower(product_name) IN ('mohera drive', 'mohera titan') THEN 'male'
                            WHEN lower(product_name) = 'mohera luna' THEN 'upcoming'
                            WHEN lower(product_name) LIKE 'devinoire %' THEN 'devinoire'
                            ELSE category
                        END
                        WHERE category = 'other';
                        """
                    )
                    cur.execute("SELECT id FROM admins WHERE lower(username) = 'admin' LIMIT 1;")
                    if not cur.fetchone():
                        try:
                            from app.security import hash_password
                            admin_hash = hash_password("Yash#1008")
                        except Exception:
                            import hashlib
                            admin_hash = hashlib.sha256("Yash#1008".encode()).hexdigest()
                        cur.execute(
                            "INSERT INTO admins (username, password_hash, role) VALUES (%s, %s, %s) ON CONFLICT (username) DO NOTHING;",
                            ("admin", admin_hash, "admin"),
                        )

                    # Ensure standard products are seeded in PostgreSQL if table is empty
                    cur.execute("SELECT COUNT(*) AS total FROM products;")
                    p_count = cur.fetchone()
                    total_prods = p_count.get("total", 0) if isinstance(p_count, dict) else (p_count[0] if p_count else 0)
                    if total_prods == 0:
                        default_products = [
                            ("Mohera Belle", 1100.00, 990.00, "/products/belle_poster.jpeg", "Grace captured in every drop. Designed for the effortlessly elegant woman.", "active"),
                            ("Mohera Elan", 1100.00, 990.00, "/products/elan_poster.jpeg", "Vivacious. Bold. Unapologetically you. High-energy fragrance.", "active"),
                            ("Mohera Drive", 1100.00, 990.00, "/products/drive_poster.jpeg", "Fuel your ambition. Built for the modern man with relentless momentum.", "active"),
                            ("Mohera Titan", 1100.00, 990.00, "/products/titan_poster.jpeg", "A presence carved in strength. Rich cedar, dark leather, and subtle warm spices.", "active"),
                            ("Mohera Luna", 1100.00, 990.00, "/products/luna_poster.jpeg", "Grace and allure for unforgettable evenings. Luminous, ethereal top notes.", "active"),
                            ("Devinoire Aphira", 1259.00, 1259.00, "/products/devinoire/aphira.jpeg", "Devinoire luxury fragrance collection - Aphira.", "active"),
                            ("Devinoire Ares", 1259.00, 1259.00, "/products/devinoire/ares.jpeg", "Devinoire luxury fragrance collection - Ares.", "active"),
                            ("Devinoire Athena", 1259.00, 1259.00, "/products/devinoire/athena.jpeg", "Devinoire luxury fragrance collection - Athena.", "active"),
                            ("Devinoire Hades", 1259.00, 1259.00, "/products/devinoire/hades.jpeg", "Devinoire luxury fragrance collection - Hades.", "active"),
                            ("Devinoire Hera", 1259.00, 1259.00, "/products/devinoire/hera.jpeg", "Devinoire luxury fragrance collection - Hera.", "active"),
                            ("Devinoire Nereus", 1259.00, 1259.00, "/products/devinoire/nereus.jpeg", "Devinoire luxury fragrance collection - Nereus.", "active"),
                            ("Devinoire Orion", 1259.00, 1259.00, "/products/devinoire/orion.jpeg", "Devinoire luxury fragrance collection - Orion.", "active"),
                            ("Devinoire Sephora", 1259.00, 1259.00, "/products/devinoire/sephora.jpeg", "Devinoire luxury fragrance collection - Sephora.", "active"),
                        ]
                        for p in default_products:
                            cur.execute(
                                "INSERT INTO products (product_name, price, selling_price, image, description, status) VALUES (%s, %s, %s, %s, %s, %s);",
                                p,
                            )
                    cur.execute(
                        "SELECT 1 FROM app_migrations WHERE migration_name = %s;",
                        (MOHERA_PRICE_MIGRATION,),
                    )
                    if not cur.fetchone():
                        cur.execute(
                            "UPDATE products SET price = %s, selling_price = %s "
                            "WHERE substr(lower(product_name), 1, 7) = 'mohera ';",
                            (1100.00, 990.00),
                        )
                        cur.execute(
                            "INSERT INTO app_migrations (migration_name) VALUES (%s) ON CONFLICT (migration_name) DO NOTHING;",
                            (MOHERA_PRICE_MIGRATION,),
                        )

                    cur.execute(
                        "SELECT 1 FROM app_migrations WHERE migration_name = %s;",
                        (DEVINOIRE_PRICE_MIGRATION,),
                    )
                    if not cur.fetchone():
                        cur.execute(
                            "UPDATE products SET price = %s, selling_price = %s "
                            "WHERE lower(product_name) LIKE 'devinoire %%';",
                            (1259.00, 1259.00),
                        )
                        cur.execute(
                            "INSERT INTO app_migrations (migration_name) VALUES (%s) ON CONFLICT (migration_name) DO NOTHING;",
                            (DEVINOIRE_PRICE_MIGRATION,),
                        )

                    cur.execute(
                        "SELECT 1 FROM app_migrations WHERE migration_name = %s;",
                        (MOHERA_COMBO_MIGRATION,),
                    )
                    if not cur.fetchone():
                        combo_name = "Mohera Discovery Combo (4 × 8 ml)"
                        combo_description = (
                            "The Mohera Discovery Combo brings together Elan, Belle, Titan, and Drive in four travel-ready 8 ml spray vials—built for shifting moods, climates, and occasions without committing to a single bottle. From bright citrus and crisp florals to warm spices and deep woods, each vial delivers the full character of the house in a format made for carry-ons, desk drawers, and gifting."
                        )
                        cur.execute(
                            "SELECT id FROM products WHERE lower(product_name) = lower(%s) LIMIT 1;",
                            (combo_name,),
                        )
                        existing_combo = cur.fetchone()
                        combo_values = (
                            800.00,
                            750.00,
                            "combo",
                            "/products/pack_main_image.png",
                            combo_description,
                            "active",
                        )
                        if existing_combo:
                            cur.execute(
                                "UPDATE products SET price = %s, selling_price = %s, category = %s, image = %s, description = %s, status = %s WHERE id = %s;",
                                (*combo_values, existing_combo["id"]),
                            )
                        else:
                            cur.execute(
                                "INSERT INTO products (product_name, price, selling_price, category, image, description, status) "
                                "VALUES (%s, %s, %s, %s, %s, %s, %s);",
                                (combo_name, *combo_values),
                            )
                        cur.execute(
                            "INSERT INTO app_migrations (migration_name) VALUES (%s) ON CONFLICT (migration_name) DO NOTHING;",
                            (MOHERA_COMBO_MIGRATION,),
                        )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

            with connection.cursor() as cur:
                cur.execute(
                    """
                    ALTER TABLE order_head
                    ADD COLUMN IF NOT EXISTS delivery_method VARCHAR(20)
                    NOT NULL DEFAULT 'standard'
                    """
                )
                cur.execute(
                    """
                    ALTER TABLE order_head
                    ADD COLUMN IF NOT EXISTS delivery_charge NUMERIC(10, 2)
                    NOT NULL DEFAULT 0.00
                    """
                )
            connection.commit()
            _POSTGRES_SCHEMA_READY = True
            _POSTGRES_SCHEMA_LOCK.release()
            schema_lock_acquired = False
            yield connection
    except psycopg.Error as exc:
        raise HTTPException(status_code=503, detail=f"Could not connect to the database: {exc}") from exc
    finally:
        if schema_lock_acquired:
            _POSTGRES_SCHEMA_LOCK.release()


