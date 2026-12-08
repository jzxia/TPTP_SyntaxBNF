import grammarcomp.equivalence.EquivalenceVerifier
import grammarcomp.grammar._
import grammarcomp.grammar.GrammarReaders._

object InspectProof {
  def main(args: Array[String]): Unit = {
    implicit val global = new GlobalContext()
    implicit val enumeration = new EnumerationContext()
    implicit val verification = new EquivalenceVerificationContext(
      printVerifcationFeedback = true,
      verificationTimeout = args(2).toInt,
      useTestcasesInVerification = args(3).toBoolean,
      testsForVerification = 50,
      maxSizeForVerification = 24)
    val start = System.nanoTime
    val verifier = new EquivalenceVerifier(
      readFromFile(args(0)).cfGrammar, readFromFile(args(1)).cfGrammar)
    println(s"Ready in ${(System.nanoTime - start) / 1000000} ms")
    val result = verifier.proveEquivalence()
    println(s"Result=$result timerExpired=${verifier.stop} elapsedMs=${(System.nanoTime - start) / 1000000}")
  }
}
