import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.regex.Pattern;

public class LegacyGateway {
    private static String readBody(HttpExchange exchange) throws IOException {
        return new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
    }

    private static void respond(HttpExchange exchange, int status, String contentType, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", contentType);
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    public static void main(String[] args) throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("0.0.0.0", 8010), 0);
        server.createContext("/legacy/partner-status", exchange -> {
            if (!"GET".equals(exchange.getRequestMethod())) {
                respond(exchange, 405, "application/json", "{\"error\":\"Método não permitido\"}");
                return;
            }
            respond(exchange, 200, "application/json; charset=utf-8",
                    "{\"parceiro\":\"LegacyBankGateway\",\"estado\":\"ATIVO\",\"protocolo\":\"JSON/XML\",\"linguagem\":\"Java\"}");
        });
        server.createContext("/legacy/validate", exchange -> {
            if (!"POST".equals(exchange.getRequestMethod())) {
                respond(exchange, 405, "application/xml; charset=utf-8", "<Resposta><Estado>ERRO</Estado></Resposta>");
                return;
            }
            String json = readBody(exchange);
            boolean valid = Pattern.compile("\"(?:referencia|reference)\"\\s*:\\s*\"[^\"]+\"").matcher(json).find()
                    && Pattern.compile("\"amount_cents\"\\s*:\\s*[1-9][0-9]*").matcher(json).find();
            if (!valid) {
                respond(exchange, 400, "application/xml; charset=utf-8",
                        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><Resposta><Estado>REJEITADA</Estado></Resposta>");
                return;
            }
            respond(exchange, 200, "application/xml; charset=utf-8",
                    "<?xml version=\"1.0\" encoding=\"UTF-8\"?><Resposta><Estado>VALIDADA</Estado><Parceiro>LegacyBankGateway</Parceiro></Resposta>");
        });
        server.start();
        System.out.println("Gateway legado Java ativo na porta 8010");
    }
}
