import java.util.StringJoiner;
import org.antlr.runtime.CommonToken;
import org.antlr.v4.Tool;
import org.antlr.v4.parse.ANTLRParser;
import org.antlr.v4.tool.ast.AltAST;
import org.antlr.v4.tool.ast.GrammarAST;
import org.antlr.v4.tool.ast.GrammarRootAST;
import org.antlr.v4.tool.ast.QuantifierAST;

/** Exports parser alternatives and source ranges from the ANTLR tool's grammar AST. */
class ReadGrammar {
    public static void main(String[] args) {
        Tool tool = new Tool(new String[] {"-encoding", "UTF-8"});
        GrammarRootAST root = tool.parseGrammar(args[0]);
        if (root == null || root.hasErrors || tool.getNumErrors() != 0) {
            throw new IllegalArgumentException("Failed to parse " + args[0]);
        }
        require(root.grammarType == ANTLRParser.COMBINED && root.getChildCount() == 2
                && root.getChild(1).getType() == ANTLRParser.RULES, root);

        GrammarAST rules = (GrammarAST) root.getChild(1);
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
                int type = root.tokenStream.get(i).getType();
                hasComment |= type == ANTLRParser.COMMENT || type == ANTLRParser.DOC_COMMENT;
            }
            System.out.printf("%s\t%d\t%d\t%b\t%s%n", name.getText(), start.getStartIndex(),
                    stop.getStopIndex() + 1, hasComment, alternatives((GrammarAST) rule.getChild(1)));
        }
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
