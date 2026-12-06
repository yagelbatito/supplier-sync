<?php
/**
 * Smadar — cache purge endpoint for the WhatsApp bot.
 *
 * Add this to the site (Code Snippets plugin, or the existing smadar mu-plugin).
 * The bot calls POST /wp-json/smadar/v1/purge after every edit so the change
 * shows on the storefront immediately, purging WP Rocket + Elementor + object
 * cache in one shot.
 *
 * Security: the request must carry the same key the bot uses
 * (BOT_ADMIN_KEY / CATEGORY_TOOL_KEY / WHATSAPP_VERIFY_TOKEN). Set SMADAR_PURGE_KEY
 * below to that value.
 */
if (!defined('ABSPATH')) { exit; }

define('SMADAR_PURGE_KEY', 'PUT-THE-SAME-KEY-THE-BOT-USES-HERE');

add_action('rest_api_init', function () {
    register_rest_route('smadar/v1', '/purge', array(
        'methods'  => 'POST',
        'permission_callback' => '__return_true',
        'callback' => function (WP_REST_Request $req) {
            $key = $req->get_param('key');
            if (!$key || !hash_equals(SMADAR_PURGE_KEY, (string) $key)) {
                return new WP_REST_Response(array('ok' => false, 'error' => 'bad key'), 403);
            }
            $done = array();

            // WP Rocket — full domain page cache
            if (function_exists('rocket_clean_domain')) {
                rocket_clean_domain();
                $done[] = 'wp_rocket';
            }
            // Elementor — regenerate CSS/files
            if (class_exists('\\Elementor\\Plugin')) {
                \Elementor\Plugin::$instance->files_manager->clear_cache();
                $done[] = 'elementor';
            }
            // Object cache / transients
            wp_cache_flush();
            $done[] = 'object';

            return new WP_REST_Response(array('ok' => true, 'purged' => $done), 200);
        },
    ));
});
