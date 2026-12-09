import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.StringJoiner;
import java.util.TreeMap;
import java.util.stream.Collectors;
import org.antlr.runtime.CommonToken;
import org.antlr.runtime.Token;
import org.antlr.v4.Tool;
import org.antlr.v4.misc.CharSupport;
import org.antlr.v4.parse.ANTLRParser;
import org.antlr.v4.tool.ast.AltAST;
import org.antlr.v4.tool.ast.GrammarAST;
import org.antlr.v4.tool.ast.GrammarRootAST;
import org.antlr.v4.tool.ast.QuantifierAST;

/** Reads parser source ranges, grammar comments, and lexer signatures. */
class ReadGrammar {
    public static void main(String[] args) throws IOException {
        Tool tool = new Tool(new String[] {"-encoding", "UTF-8"});
        GrammarRootAST root = tool.parseGrammar(args[0]);
        if (root == null || root.hasErrors || tool.getNumErrors() != 0) {
            throw new IllegalArgumentException("Failed to parse " + args[0]);
        }
        require(root.grammarType == ANTLRParser.COMBINED && root.getChildCount() == 2
                && root.getChild(1).getType() == ANTLRParser.RULES, root);

        GrammarAST rules = (GrammarAST) root.getChild(1);
        if (args.length == 2) {
            if (args[1].equals("--strip-comments")) {
                stripComments(root, Path.of(args[0]));
            } else {
                lexerSignature(root, rules, Path.of(args[1]));
            }
            return;
        }

        for (GrammarAST rule : rules.getChildrenAsArray()) {
            GrammarAST name = (GrammarAST) rule.getChild(0);
            if (name.getType() == ANTLRParser.TOKEN_REF) {
                continue;
            }
            require(rule.getType() == ANTLRParser.RULE && name.getType() == ANTLRParser.RULE_REF
                    && rule.getChildCount() == 2 && rule.getChild(1).getType() == ANTLRParser.BLOCK, rule);
            int first = rule.getTokenStartIndex();
            int last = rule.getTokenStopIndex();
            CommonToken start = (CommonToken) root.tokenStream.get(first);
            CommonToken stop = (CommonToken) root.tokenStream.get(last);
            require(start.getText().equals(name.getText()) && stop.getType() == ANTLRParser.SEMI, rule);
            boolean hasComment = false;
            for (int i = first; i <= last; i++) {
                hasComment |= isComment(root.tokenStream.get(i));
            }
            System.out.printf("%s\t%d\t%d\t%b\t%s%n", name.getText(), start.getStartIndex(),
                    stop.getStopIndex() + 1, hasComment, alternatives((GrammarAST) rule.getChild(1)));
        }
    }

    private static boolean isComment(Token token) {
        return token.getType() == ANTLRParser.COMMENT || token.getType() == ANTLRParser.DOC_COMMENT;
    }

    private static boolean isHorizontalSpace(char c) {
        return c == ' ' || c == '\t';
    }

    private static boolean isLineBreak(char c) {
        return c == '\r' || c == '\n';
    }

    private static void stripComments(GrammarRootAST root, Path path) throws IOException {
        StringBuilder text = new StringBuilder(Files.readString(path));
        // ANTLR source offsets and StringBuilder both count UTF-16 code units.
        for (int i = root.tokenStream.size() - 1; i >= 0; i--) {
            Token token = root.tokenStream.get(i);
            if (!isComment(token)) {
                continue;
            }
            CommonToken comment = (CommonToken) token;
            int start = comment.getStartIndex();
            int end = comment.getStopIndex() + 1;
            int left = start;
            int right = end;
            while (left > 0 && isHorizontalSpace(text.charAt(left - 1))) {
                left--;
            }
            while (right < text.length() && isHorizontalSpace(text.charAt(right))) {
                right++;
            }
            if (right < text.length() && !isLineBreak(text.charAt(right))) {
                // Keep the neighboring grammar tokens separate.
                text.replace(start, end, " ");
                continue;
            }
            if (left == 0 || isLineBreak(text.charAt(left - 1))) {
                // Remove standalone comment lines, including CRLF endings.
                if (right < text.length() && text.charAt(right) == '\r') {
                    right++;
                }
                if (right < text.length() && text.charAt(right) == '\n') {
                    right++;
                }
                int preceding = left;
                if (preceding > 0 && text.charAt(preceding - 1) == '\n') {
                    preceding--;
                }
                if (preceding > 0 && text.charAt(preceding - 1) == '\r') {
                    preceding--;
                }
                while (preceding > 0 && isHorizontalSpace(text.charAt(preceding - 1))) {
                    preceding--;
                }
                if (preceding == 0 || isLineBreak(text.charAt(preceding - 1))) {
                    // Keep one blank separator when a comment block had one on each side.
                    while (right < text.length() && isLineBreak(text.charAt(right))) {
                        right++;
                    }
                }
            }
            text.delete(left, right);
        }
        System.out.print(text);
    }

    private static void lexerSignature(GrammarRootAST root, GrammarAST rules, Path vocabulary)
            throws IOException {
        List<List<String>> explicitRules = new ArrayList<>();
        Set<String> explicitNames = new HashSet<>();
        boolean usesTokenNumbers = false;
        for (GrammarAST rule : rules.getChildrenAsArray()) {
            var name = rule.getChild(0);
            if (name.getType() != ANTLRParser.TOKEN_REF) {
                continue;
            }
            explicitNames.add(name.getText());
            // Custom code can inspect or assign numeric token IDs.
            usesTokenNumbers |= !rule.getNodesWithType(ANTLRParser.ACTION).isEmpty()
                    || !rule.getNodesWithType(ANTLRParser.SEMPRED).isEmpty();
            for (GrammarAST command : rule.getNodesWithType(ANTLRParser.LEXER_ACTION_CALL)) {
                if (command.getChild(0).getText().equals("type")) {
                    var argument = command.getChild(1);
                    usesTokenNumbers |= argument.getType() == ANTLRParser.INT
                            || argument.getText().matches("T__[0-9]+");
                }
            }
            List<String> ruleTokens = new ArrayList<>();
            for (int i = rule.getTokenStartIndex(); i <= rule.getTokenStopIndex(); i++) {
                Token token = root.tokenStream.get(i);
                if (token.getChannel() == Token.DEFAULT_CHANNEL && !isComment(token)) {
                    ruleTokens.add(quote(token.getText()));
                }
            }
            explicitRules.add(ruleTokens);
        }

        List<String> entries = Files.readAllLines(vocabulary);
        var aliasesById = new TreeMap<Integer, List<String>>();
        for (String line : entries) {
            int delimiter = line.lastIndexOf('=');
            var aliases = aliasesById.computeIfAbsent(Integer.parseInt(line.substring(delimiter + 1)),
                    ignored -> new ArrayList<>());
            aliases.add(line.substring(0, delimiter));
        }

        Set<String> syntheticNames = aliasesById.values().stream().flatMap(List::stream)
                .filter(name -> name.matches("T__[0-9]+") && !explicitNames.contains(name))
                .collect(Collectors.toSet());
        List<String> aliasGroups = new ArrayList<>();
        List<String> implicitLiterals = new ArrayList<>();
        var literalPriority = new TreeMap<String, List<String>>();
        var implicitRules = new ArrayList<List<String>>();
        for (List<String> aliases : aliasesById.values()) {
            String implicitName = aliases.stream().filter(syntheticNames::contains).findFirst().orElse(null);
            aliases.removeIf(syntheticNames::contains);
            aliasGroups.add(aliases.stream().sorted().map(ReadGrammar::quote).toList().toString());
            if (implicitName != null) {
                for (String literal : aliases) {
                    if (literal.startsWith("'")) {
                        String decoded = CharSupport.getStringFromGrammarStringLiteral(literal);
                        String quoted = quote(literal);
                        implicitLiterals.add(quoted);
                        implicitRules.add(List.of(quote(implicitName), quoted));
                        literalPriority.computeIfAbsent(decoded, ignored -> new ArrayList<>()).add(quoted);
                    }
                }
            }
        }
        for (GrammarAST ref : rules.getNodesWithType(ANTLRParser.TOKEN_REF)) {
            usesTokenNumbers |= syntheticNames.contains(ref.getText());
        }

        // ANTLR places implicit literal rules first. These case-sensitive
        // strings can tie only when their decoded spelling is identical.
        var fixedOrders = usesTokenNumbers ? List.of(implicitLiterals)
                : literalPriority.values().stream().filter(group -> group.size() > 1).toList();
        System.out.println(fixedOrders);
        aliasGroups.sort(String::compareTo);
        System.out.println(usesTokenNumbers ? entries.stream().sorted().map(ReadGrammar::quote).toList()
                : aliasGroups);
        System.out.println(explicitRules);
        // If pruning would change the lexer, these rules can be declared explicitly
        // before the original rules to reproduce ANTLR's implicit rules in order.
        var firstRule = (GrammarAST) rules.getChild(0);
        var firstToken = (CommonToken) root.tokenStream.get(firstRule.getTokenStartIndex());
        System.out.printf("[%d, %s]%n", firstToken.getStartIndex(), implicitRules);
    }

    private static String alternatives(GrammarAST block) {
        require(block.getType() == ANTLRParser.BLOCK || block.getType() == ANTLRParser.SET, block);
        boolean set = block.getType() == ANTLRParser.SET;
        StringJoiner alternatives = new StringJoiner(",", "[", "]");
        for (GrammarAST child : block.getChildrenAsArray()) {
            if (set) {
                alternatives.add("[" + element(child) + "]");
            } else {
                require(child instanceof AltAST alt && alt.altLabel == null
                        && alt.getNumberOfOptions() == 0, child);
                StringJoiner sequence = new StringJoiner(",", "[", "]");
                for (GrammarAST element : child.getChildrenAsArray()) {
                    if (element.getType() == ANTLRParser.EPSILON) {
                        require(child.getChildCount() == 1, child);
                    } else {
                        sequence.add(element(element));
                    }
                }
                alternatives.add(sequence.toString());
            }
        }
        return alternatives.toString();
    }

    private static String element(GrammarAST node) {
        String quantifier = switch (node.getType()) {
            case ANTLRParser.OPTIONAL -> "?";
            case ANTLRParser.CLOSURE -> "*";
            case ANTLRParser.POSITIVE_CLOSURE -> "+";
            default -> "";
        };
        if (!quantifier.isEmpty()) {
            require(node.getChildCount() == 1 && ((QuantifierAST) node).isGreedy(), node);
            return "[" + alternatives((GrammarAST) node.getChild(0)) + "," + quote(quantifier) + "]";
        }
        return switch (node.getType()) {
            case ANTLRParser.BLOCK, ANTLRParser.SET -> "[" + alternatives(node) + ",\"\"]";
            case ANTLRParser.RULE_REF, ANTLRParser.TOKEN_REF, ANTLRParser.STRING_LITERAL -> {
                require(node.getChildCount() == 0, node);
                yield quote(node.getText());
            }
            default -> throw new IllegalArgumentException("Unsupported grammar construct: " + node.toStringTree());
        };
    }

    private static void require(boolean condition, GrammarAST node) {
        if (!condition) {
            throw new IllegalArgumentException("Unsupported grammar construct: " + node.toStringTree());
        }
    }

    private static String quote(String value) {
        StringBuilder result = new StringBuilder("\"");
        for (char c : value.toCharArray()) {
            switch (c) {
                case '\\' -> result.append("\\\\");
                case '"' -> result.append("\\\"");
                default -> {
                    if (c < 32) {
                        result.append(String.format("\\u%04x", (int) c));
                    } else {
                        result.append(c);
                    }
                }
            }
        }
        return result.append('"').toString();
    }
}
