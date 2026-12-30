<?php
/**
 * Plugin Name: Smadar - מעקב ייצור אישי
 * Description: הזנת הזמנות בייצור אישי, הפקת הזמנה ליצרן ומעקב. אותם נתונים זמינים גם בבוט הוואטסאפ.
 * Version: 1.1
 *
 * One private table, one page (wp-admin/admin-post.php?action=smadar_production)
 * and these routes, shared by the page and the WhatsApp bot:
 *   GET  /wp-json/smadar/v1/production          list / search
 *   GET  /wp-json/smadar/v1/production/lookup   shop customers whose phone ends with a number
 *   POST /wp-json/smadar/v1/production          add an item
 *   POST /wp-json/smadar/v1/production/<id>     update an item
 *
 * Security: everything needs a WordPress login that may manage the shop. Rows
 * are never deleted: a deleted item is only marked "cancelled", so it can be restored.
 *
 * `swatches` holds the photos of the fabric, the material and the leg, one
 * "attachment id|label" line each. (fabric_photo_id is the single photo of
 * version 1.0; its value was moved to `swatches`.)
 */
if (!defined('ABSPATH')) { exit; }

if (!function_exists('smadar_production_table')) {

    function smadar_production_table() {
        global $wpdb;
        return $wpdb->prefix . 'smadar_production';
    }

    /** Text columns the bot may write, with their maximum length. */
    function smadar_production_fields() {
        return array(
            'grp' => 40, 'order_no' => 20, 'customer' => 120, 'phone' => 30, 'city' => 80,
            'product' => 200, 'qty' => 20, 'kind' => 20, 'maker' => 60, 'material' => 200,
            'material_qty' => 60, 'leg' => 80, 'notes' => 2000, 'due' => 10,
            'ordered_by' => 40, 'order_date' => 10, 'cost' => 12, 'maker_notes' => 2000,
        );
    }

    function smadar_production_install() {
        if (get_option('smadar_production_db') === '2') { return; }
        global $wpdb;
        require_once ABSPATH . 'wp-admin/includes/upgrade.php';
        $table = smadar_production_table();
        dbDelta("CREATE TABLE $table (
  id bigint(20) unsigned NOT NULL AUTO_INCREMENT,
  uid varchar(80) NOT NULL,
  grp varchar(40) NOT NULL DEFAULT '',
  order_no varchar(20) NOT NULL DEFAULT '',
  customer varchar(120) NOT NULL DEFAULT '',
  phone varchar(30) NOT NULL DEFAULT '',
  city varchar(80) NOT NULL DEFAULT '',
  product varchar(200) NOT NULL DEFAULT '',
  qty varchar(20) NOT NULL DEFAULT '',
  kind varchar(20) NOT NULL DEFAULT '',
  maker varchar(60) NOT NULL DEFAULT '',
  material varchar(200) NOT NULL DEFAULT '',
  material_qty varchar(60) NOT NULL DEFAULT '',
  leg varchar(80) NOT NULL DEFAULT '',
  notes text NOT NULL,
  due varchar(10) NOT NULL DEFAULT '',
  photo_id bigint(20) unsigned NOT NULL DEFAULT 0,
  fabric_photo_id bigint(20) unsigned NOT NULL DEFAULT 0,
  status varchar(12) NOT NULL DEFAULT 'work',
  created_at varchar(19) NOT NULL DEFAULT '',
  sent_at varchar(19) NOT NULL DEFAULT '',
  changed_at varchar(19) NOT NULL DEFAULT '',
  ordered_by varchar(40) NOT NULL DEFAULT '',
  order_date varchar(10) NOT NULL DEFAULT '',
  cost varchar(12) NOT NULL DEFAULT '',
  maker_notes text NOT NULL,
  swatches text NOT NULL,
  arrived_at varchar(19) NOT NULL DEFAULT '',
  delivered_at varchar(19) NOT NULL DEFAULT '',
  updated_at varchar(19) NOT NULL DEFAULT '',
  PRIMARY KEY  (id),
  UNIQUE KEY uid (uid),
  KEY order_no (order_no),
  KEY status (status)
) " . $wpdb->get_charset_collate() . ';');
        if (count(array_intersect(array('cost', 'maker_notes', 'swatches'), (array) $wpdb->get_col("SHOW COLUMNS FROM $table"))) < 3) { return; }
        $old = $wpdb->get_results("SELECT id, kind, fabric_photo_id FROM $table WHERE fabric_photo_id > 0 AND swatches = ''", ARRAY_A);
        foreach ((array) $old as $row) {
            $line = $row['fabric_photo_id'] . '|' . ($row['kind'] === 'נגרות' ? 'חומר' : 'בד') . "\n";
            $wpdb->update($table, array('swatches' => $line, 'fabric_photo_id' => 0), array('id' => $row['id']));
        }
        update_option('smadar_production_db', '2');
    }

    /** "12|label" lines → list of photos. */
    function smadar_production_swatches($text) {
        $out = array();
        foreach (explode("\n", (string) $text) as $line) {
            $part = explode('|', $line, 2);
            if ((int) $part[0]) { $out[] = array('id' => (int) $part[0], 'label' => isset($part[1]) ? $part[1] : ''); }
        }
        return $out;
    }

    function smadar_production_swatch_line($id, $label) {
        $label = is_scalar($label) ? str_replace('|', ' ', sanitize_text_field((string) $label)) : '';
        $id = absint($id);
        return $id && get_post_type($id) === 'attachment' ? $id . '|' . mb_substr($label, 0, 60) . "\n" : '';
    }

    function smadar_production_thumb($id) {
        return (string) (wp_get_attachment_image_url($id, 'medium') ?: wp_get_attachment_url($id));
    }

    function smadar_production_allowed() {
        return current_user_can('manage_woocommerce') || current_user_can('manage_options');
    }

    function smadar_production_out($row) {
        $row['id'] = (int) $row['id'];
        $id = $row['photo_id'] = (int) $row['photo_id'];
        $row['photo_url'] = $id ? (string) wp_get_attachment_url($id) : '';
        $row['photo_thumb'] = $id ? smadar_production_thumb($id) : '';
        $list = array();
        foreach (smadar_production_swatches($row['swatches']) as $one) {
            $src = (string) wp_get_attachment_url($one['id']);
            if ($src) { $list[] = $one + array('url' => $src, 'thumb' => smadar_production_thumb($one['id'])); }
        }
        $row['swatches'] = $list;
        unset($row['fabric_photo_id']);
        $row['fabric_photo_url'] = $list ? $list[0]['url'] : '';
        return $row;
    }

    function smadar_production_row($id) {
        global $wpdb;
        return $wpdb->get_row($wpdb->prepare(
            'SELECT * FROM ' . smadar_production_table() . ' WHERE id = %d', $id), ARRAY_A);
    }

    /** The writable values present in the request, cleaned. */
    function smadar_production_in(WP_REST_Request $req) {
        $data = array();
        foreach (smadar_production_fields() as $name => $max) {
            $value = $req->get_param($name);
            if ($value === null || !is_scalar($value)) { continue; }
            $value = in_array($name, array('notes', 'maker_notes'), true) ? sanitize_textarea_field($value) : sanitize_text_field($value);
            $data[$name] = mb_substr($value, 0, $max);
        }
        if (isset($data['cost'])) {
            $data['cost'] = str_replace(',', '', $data['cost']);
            if (!preg_match('/^\d{1,8}(\.\d{1,2})?$/', $data['cost'])) { $data['cost'] = ''; }
        }
        if ($req->get_param('photo_id') !== null) { $data['photo_id'] = absint($req->get_param('photo_id')); }
        if (is_array($req->get_param('swatches'))) {       // the page sends the whole list
            $data['swatches'] = '';
            foreach (array_slice($req->get_param('swatches'), 0, 12) as $one) {
                if (is_array($one)) { $data['swatches'] .= smadar_production_swatch_line($one['id'] ?? 0, $one['label'] ?? ''); }
            }
        }
        return $data;
    }

    function smadar_production_reply($data, $status = 200) {
        $res = new WP_REST_Response($data, $status);
        $res->header('Cache-Control', 'no-store, private');
        return $res;
    }

    function smadar_production_list(WP_REST_Request $req) {
        global $wpdb;
        $where = array('1=1');
        $args = array();
        $statuses = array_intersect(
            explode(',', (string) $req->get_param('status')), array('work', 'here', 'done', 'cancelled'));
        if ($statuses) {
            $where[] = 'status IN (' . implode(',', array_fill(0, count($statuses), '%s')) . ')';
            $args = array_merge($args, array_values($statuses));
        }
        if ($req->get_param('status') === 'open') {    // open orders, with what was already delivered in them
            $where[] = "status <> 'cancelled' AND grp IN (SELECT grp FROM (SELECT DISTINCT grp FROM "
                . smadar_production_table() . " WHERE status IN ('work', 'here')) AS open_orders)";
        }
        foreach (array('order_no', 'grp') as $name) {
            if ((string) $req->get_param($name) !== '') {
                $where[] = "$name = %s";
                $args[] = (string) $req->get_param($name);
            }
        }
        foreach (preg_split('/\s+/u', trim((string) $req->get_param('q')), 6, PREG_SPLIT_NO_EMPTY) as $word) {
            $where[] = "CONCAT_WS(' ', order_no, customer, phone, city, product, maker, material) LIKE %s";
            $args[] = '%' . $wpdb->esc_like($word) . '%';
        }
        $limit = (int) $req->get_param('limit');
        $args[] = $limit > 0 ? min($limit, 1000) : 1000;
        $rows = $wpdb->get_results($wpdb->prepare(
            'SELECT * FROM ' . smadar_production_table() . ' WHERE ' . implode(' AND ', $where)
            . ' ORDER BY id DESC LIMIT %d', $args), ARRAY_A);
        if ($wpdb->last_error) { return new WP_Error('db', 'read failed', array('status' => 500)); }
        return smadar_production_reply(array_map('smadar_production_out', $rows));
    }

    function smadar_production_add(WP_REST_Request $req) {
        global $wpdb;
        $table = smadar_production_table();
        $uid = sanitize_text_field((string) $req->get_param('uid'));
        $data = smadar_production_in($req) + array('notes' => '', 'maker_notes' => '', 'swatches' => '');
        if ($uid === '' || strlen($uid) > 80 || empty($data['order_no']) || empty($data['product']) || empty($data['grp'])) {
            return new WP_Error('bad_item', 'uid, grp, order_no and product are required', array('status' => 400));
        }
        // The same message can arrive twice; the second time returns the first row.
        $find = $wpdb->prepare("SELECT id FROM $table WHERE uid = %s", $uid);
        $id = (int) $wpdb->get_var($find);
        if (!$id) {
            $now = current_time('mysql');
            if (empty($data['order_date'])) { $data['order_date'] = substr($now, 0, 10); }
            $ok = $wpdb->insert($table, $data + array(
                'uid' => $uid, 'status' => 'work', 'created_at' => $now, 'updated_at' => $now));
            $id = $ok ? (int) $wpdb->insert_id : (int) $wpdb->get_var($find);
        }
        $row = $id ? smadar_production_row($id) : null;
        return $row ? smadar_production_reply(smadar_production_out($row), 201)
                    : new WP_Error('db', 'write failed', array('status' => 500));
    }

    /** Delete a replaced photo's file: only one uploaded for this tracker and used nowhere else in it. */
    function smadar_production_drop_photo($id) {
        global $wpdb;
        if (!$id || strpos(basename((string) get_attached_file($id)), 'production-') !== 0) { return; }
        $used = $wpdb->get_var($wpdb->prepare(      // a duplicated item shares its photos
            'SELECT COUNT(*) FROM ' . smadar_production_table()
            . " WHERE photo_id = %d OR CONCAT('\n', swatches) LIKE %s", $id, "%\n" . $id . '|%'));
        if ($used === '0') { wp_delete_attachment($id, true); }
    }

    function smadar_production_update(WP_REST_Request $req) {
        global $wpdb;
        $row = smadar_production_row((int) $req['id']);
        if (!$row) { return new WP_Error('not_found', 'no such item', array('status' => 404)); }
        $data = smadar_production_in($req);
        $status = $req->get_param('status');
        $now = current_time('mysql');
        // The order itself changed (not its status). Filling in who makes or took it, or a first photo, is no change.
        foreach ($data as $name => $value) {
            if ((string) $row[$name] === (string) $value) { continue; }
            $filling = in_array($name, array('maker', 'kind', 'ordered_by', 'photo_id', 'swatches', 'cost'), true) && !$row[$name];
            if (!$filling && !in_array($name, array('grp', 'phone', 'due'), true)) { $data['changed_at'] = $now; break; }
        }
        if ($status !== null) {
            if (!in_array($status, array('work', 'here', 'done', 'cancelled'), true)) {
                return new WP_Error('bad_status', 'unknown status', array('status' => 400));
            }
            $data['status'] = $status;
            if ($status === 'work') { $data['arrived_at'] = ''; $data['delivered_at'] = ''; }
            if ($status === 'here') { $data['delivered_at'] = ''; }
            if (in_array($status, array('here', 'done'), true) && $row['arrived_at'] === '') { $data['arrived_at'] = $now; }
            $restored = $row['status'] === 'cancelled' && $row['delivered_at'] !== '';
            if ($status === 'done' && !$restored) { $data['delivered_at'] = $now; }
        }
        if ($req->get_param('sent')) { $data['sent_at'] = $now; }   // the order sheet went to the maker
        $data['updated_at'] = $now;
        if ($wpdb->update(smadar_production_table(), $data, array('id' => (int) $row['id'])) === false) {
            return new WP_Error('db', 'write failed', array('status' => 500));
        }
        // One photo from the bot is added in one statement: two sent together arrive in parallel.
        $line = smadar_production_swatch_line($req->get_param('fabric_photo_id'),
            $req->get_param('swatch_label') ?? ($row['kind'] === 'נגרות' ? 'חומר' : 'בד'));
        if ($line !== '' && !$wpdb->query($wpdb->prepare(
                'UPDATE ' . smadar_production_table() . ' SET swatches = CONCAT(swatches, %s) WHERE id = %d', $line, $row['id']))) {
            return new WP_Error('db', 'write failed', array('status' => 500));
        }
        if (isset($data['photo_id']) && (int) $row['photo_id'] !== $data['photo_id']) { smadar_production_drop_photo((int) $row['photo_id']); }
        if (isset($data['swatches'])) {
            $kept = wp_list_pluck(smadar_production_swatches($data['swatches']), 'id');
            foreach (smadar_production_swatches($row['swatches']) as $one) {
                if (!in_array($one['id'], $kept, true)) { smadar_production_drop_photo($one['id']); }
            }
        }
        return smadar_production_reply(smadar_production_out(smadar_production_row((int) $row['id'])));
    }

    /** Shop customers whose phone ends with the order number (that is how it is made). */
    function smadar_production_lookup(WP_REST_Request $req) {
        $digits = preg_replace('/\D/', '', (string) $req->get_param('order_no'));
        $found = array();
        if (strlen($digits) >= 4 && function_exists('wc_order_search')) {
            $ids = array_map('intval', wc_order_search($digits));
            rsort($ids);
            foreach (array_slice($ids, 0, 200) as $id) {
                $order = wc_get_order($id);
                if (!$order || !is_callable(array($order, 'get_billing_phone'))) { continue; }
                $phone = preg_replace('/\D/', '', $order->get_billing_phone());
                if ($phone === '' || substr($phone, -strlen($digits)) !== $digits) { continue; }
                $key = substr($phone, -9);
                if (isset($found[$key])) { continue; }
                $found[$key] = array(
                    'customer' => trim($order->get_billing_first_name() . ' ' . $order->get_billing_last_name()),
                    'phone' => $order->get_billing_phone(),
                    'city' => $order->get_shipping_city() ?: $order->get_billing_city(),
                );
            }
        }
        return smadar_production_reply(array_values($found));
    }

    /** The full-screen page. Data is loaded by app.js through the routes above. */
    function smadar_production_page() {
        if (!is_user_logged_in()) { auth_redirect(); }
        if (!smadar_production_allowed()) { wp_die('אין הרשאה לצפות במעקב הייצור.', '', array('response' => 403)); }
        nocache_headers();
        header('X-Frame-Options: SAMEORIGIN');
        header('Content-Type: text/html; charset=utf-8');
        $file = function ($name) {
            return esc_url(plugins_url($name, __FILE__) . '?v=' . filemtime(__DIR__ . '/' . $name));
        };
        $config = array(
            'api' => esc_url_raw(rest_url('smadar/v1/production')),
            'media' => esc_url_raw(rest_url('wp/v2/media')),
            'nonce' => wp_create_nonce('wp_rest'),
            'store' => get_bloginfo('name'),
        );
        echo '<!doctype html><html lang="he" dir="rtl"><head><meta charset="utf-8">'
            . '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
            . '<meta name="apple-mobile-web-app-title" content="ייצור"><title>מעקב ייצור אישי</title>'
            . '<link rel="stylesheet" href="' . $file('app.css') . '"></head><body><div id="app"></div>'
            . '<script>window.SMADAR=' . wp_json_encode($config, JSON_HEX_TAG | JSON_HEX_AMP) . '</script>'
            . '<script src="' . $file('app.js') . '"></script></body></html>';
        exit;
    }

    add_action('init', 'smadar_production_install');
    add_action('admin_post_smadar_production', 'smadar_production_page');
    add_action('admin_post_nopriv_smadar_production', 'smadar_production_page');
    add_action('admin_menu', function () {
        $can = current_user_can('manage_woocommerce') ? 'manage_woocommerce' : 'manage_options';
        add_menu_page('מעקב ייצור', 'מעקב ייצור', $can, 'admin-post.php?action=smadar_production', '', 'dashicons-hammer', 56);
    });

    add_action('rest_api_init', function () {
        $common = array('permission_callback' => 'smadar_production_allowed');
        register_rest_route('smadar/v1', '/production', array(
            $common + array('methods' => 'GET', 'callback' => 'smadar_production_list'),
            $common + array('methods' => 'POST', 'callback' => 'smadar_production_add'),
        ));
        register_rest_route('smadar/v1', '/production/lookup',
            $common + array('methods' => 'GET', 'callback' => 'smadar_production_lookup'));
        register_rest_route('smadar/v1', '/production/(?P<id>\d+)',
            $common + array('methods' => 'POST', 'callback' => 'smadar_production_update'));
    });
}
