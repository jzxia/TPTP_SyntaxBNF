import grammarcomp.equivalence.EquivalenceVerifier
import grammarcomp.grammar._
import grammarcomp.grammar.GrammarReaders._

object VerifyRewrite {
  def main(args: Array[String]): Unit = {
    if (args.toList == List("--version")) {
      println("EPFL GrammarComparison bridge 1")
    } else {
      require(args.length == 3, "Expected before.gram after.gram timeout-seconds")
      implicit val global = new GlobalContext()
      implicit val enumeration = new EnumerationContext()
      implicit val verification = new EquivalenceVerificationContext(
        printVerifcationFeedback = false,
        verificationTimeout = args(2).toInt,
        testsForVerification = 50,
        maxSizeForVerification = 24)
      val before = readFromFile(args(0)).cfGrammar
      val after = readFromFile(args(1)).cfGrammar
      new EquivalenceVerifier(before, after).proveEquivalence() match {
        case Some(true) => println("EPFL: equivalent")
        case Some(false) => println("EPFL: different")
        case None => println("EPFL: unknown")
      }
    }
  }
}
