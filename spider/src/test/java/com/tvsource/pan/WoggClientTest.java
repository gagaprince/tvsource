package com.tvsource.pan;

import java.io.ByteArrayOutputStream;
import java.io.FileInputStream;
import java.io.InputStream;

public final class WoggClientTest {
    private WoggClientTest() {
    }

    public static void main(String[] args) throws Exception {
        String searchHtml;
        String detailHtml;
        if (args.length == 2) {
            searchHtml = readFile(args[0]);
            detailHtml = readFile(args[1]);
        } else {
            searchHtml = "<div class=\"module-search-item\">"
                    + "<a href=\"/voddetail/76340.html\" title=\"庆余年 第一季\"></a>"
                    + "<img data-src=\"//img.example.com/qyn.jpg\">"
                    + "<a class=\"video-serial\">全36集</a><span>2019</span></div>";
            detailHtml = "<h1 class=\"page-title\">庆余年 第一季</h1>"
                    + "<p class=\"sqjj_a\">这是一段完整的影片简介内容</p>"
                    + "<div class=\"module-row-one\"><a "
                    + "data-clipboard-text=\"https://pan.quark.cn/s/eb95ac9c00f0\"></a></div>"
                    + "<div class=\"module-row-one\"><a "
                    + "href=\"https://pan.quark.cn/s/a0d3855a073e?pwd=abcd\"></a></div>";
        }

        java.util.List<WoggClient.SearchItem> items =
                WoggClient.parseSearch(searchHtml, "https://www.wogg.net");
        require(!items.isEmpty(), "should parse at least one search item");
        WoggClient.SearchItem first = items.get(0);
        require(first.detailId > 0, "detail id is required");
        require(first.title.contains("庆余年"), "title should be preserved");
        require(first.poster.startsWith("https://"), "poster should be normalized");

        WoggClient.Detail detail = WoggClient.parseDetail(detailHtml);
        require(detail.title.contains("庆余年"), "detail title should be parsed");
        require(detail.content.length() >= 10, "detail description should be parsed");
        require(detail.shares.size() >= 1, "quark share should be parsed");
        require(detail.shares.get(0).url.startsWith("https://pan.quark.cn/s/"), "share URL should be normalized");
        System.out.println("WoggClientTest OK: " + items.size() + " search items, "
                + detail.shares.size() + " shares");
    }

    private static String readFile(String path) throws Exception {
        InputStream input = new FileInputStream(path);
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        int count;
        while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
        input.close();
        return new String(output.toByteArray(), "UTF-8");
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }
}
