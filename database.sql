CREATE DATABASE IF NOT EXISTS tiarawigs_db
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE tiarawigs_db;

CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    email VARCHAR(180) NOT NULL UNIQUE,
    password_hash VARCHAR(255),
    role ENUM('customer','admin') NOT NULL DEFAULT 'customer',
    oauth_provider VARCHAR(40) DEFAULT NULL,
    oauth_id VARCHAR(120) DEFAULT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_users_oauth (oauth_provider, oauth_id)
);

CREATE TABLE IF NOT EXISTS products (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(160) NOT NULL,
    category ENUM('Lace Front Wigs', 'Closure Wigs', 'Bundles & Frontals', 'Braided Wigs', 'Hair Care & Accessories') NOT NULL,
    hair_texture VARCHAR(80) DEFAULT NULL,
    description TEXT,
    price_ghs DECIMAL(10,2) NOT NULL,
    image_url VARCHAR(500) NOT NULL,
    is_out_of_stock BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS product_sizes (
    id INT AUTO_INCREMENT PRIMARY KEY,
    product_id INT NOT NULL,
    size_label VARCHAR(10) NOT NULL,
    stock_qty INT NOT NULL DEFAULT 0,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cart_items (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    product_id INT NOT NULL,
    size_label VARCHAR(10) NOT NULL,
    quantity INT NOT NULL DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_cart_line (user_id, product_id, size_label),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS orders (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    customer_name VARCHAR(120) DEFAULT NULL,
    phone VARCHAR(30) DEFAULT NULL,
    delivery_address TEXT DEFAULT NULL,
    total_amount_ghs DECIMAL(10,2) NOT NULL,
    delivery_zone VARCHAR(120) DEFAULT NULL,
    delivery_fee_ghs DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    paystack_reference VARCHAR(190) DEFAULT NULL,
    payment_status ENUM('pending','paid','failed') NOT NULL DEFAULT 'pending',
    order_status ENUM('pending','processing','shipped','delivered','cancelled') NOT NULL DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS order_items (
    id INT AUTO_INCREMENT PRIMARY KEY,
    order_id INT NOT NULL,
    product_id INT NOT NULL,
    size_label VARCHAR(10) NOT NULL,
    quantity INT NOT NULL,
    unit_price_ghs DECIMAL(10,2) NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE,
    FOREIGN KEY (product_id) REFERENCES products(id)
);

-- Sample Tiarawigs products
INSERT INTO products (name, category, hair_texture, description, price_ghs, image_url, is_out_of_stock) VALUES
('Tiara HD Lace Front Wig — Bone Straight', 'Lace Front Wigs',
 'HD Lace • Bone Straight • 13x4',
 'A pre-plucked HD lace front wig with a natural hairline, breathable lace, and a silky bone-straight finish. Best for sleek ponytails, middle parts, and polished everyday glamour.',
 1450.00, 'https://images.pexels.com/photos/30661047/pexels-photo-30661047.jpeg?auto=compress&cs=tinysrgb&w=1200', FALSE),
('Tiara Virgin Bundles & Frontal — Deep Wave', 'Bundles & Frontals',
 'Virgin Hair • Deep Wave • 3 Bundles + Frontal',
 'Three bundles of raw virgin deep-wave hair paired with a matching frontal for volume, movement, and a seamless install. A favourite for full, bouncy protective styles.',
 980.00, 'https://images.pexels.com/photos/14730867/pexels-photo-14730867.jpeg?auto=compress&cs=tinysrgb&w=1200', FALSE),
('Tiara Knotless Braided Wig — Fulani Stages', 'Braided Wigs',
 'Pre-Sewn Braids • Knotless • Fulani',
 'A lightweight pre-sewn knotless braid wig with Fulani-inspired parts and a natural-looking scalp. An easy protective-style option with premium texture and shine.',
 1750.00, 'https://images.pexels.com/photos/37600591/pexels-photo-37600591.jpeg?auto=compress&cs=tinysrgb&w=1200', FALSE),
('Tiara Monoi & Argan Hair Ritual Set', 'Hair Care & Accessories',
 'Monoi + Argan • Ritual Set',
 'A curated hair-care ritual with monoi oil, argan treatment, and a satin bonnet to protect investments in wigs, bundles, and braids. Temporarily unavailable while we restock.',
 320.00, 'https://images.pexels.com/photos/9909784/pexels-photo-9909784.jpeg?auto=compress&cs=tinysrgb&w=1200', TRUE);

-- Lengths for lace front and bundle products
INSERT INTO product_sizes (product_id, size_label, stock_qty) VALUES
(1, '12"', 8),
(1, '14"', 10),
(1, '16"', 14),
(1, '18"', 12),
(1, '20"', 9),
(1, '22"', 7),
(1, '24"', 6),
(1, '26"', 4),
(1, '28"', 3),
(1, '30"', 2),
(2, '12"', 6),
(2, '14"', 9),
(2, '16"', 11),
(2, '18"', 10),
(2, '20"', 8),
(2, '22"', 6),
(2, '24"', 5),
(2, '26"', 4),
(2, '28"', 3),
(2, '30"', 2);

-- Braided wig lengths
INSERT INTO product_sizes (product_id, size_label, stock_qty) VALUES
(3, '14"', 5),
(3, '18"', 6),
(3, '22"', 4),
(3, '26"', 3),
(3, '30"', 2);

-- Hair care uses the Standard option
INSERT INTO product_sizes (product_id, size_label, stock_qty) VALUES
(4, 'Standard', 8);
