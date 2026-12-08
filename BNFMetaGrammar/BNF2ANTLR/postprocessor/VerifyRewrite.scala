import java.util.concurrent.TimeUnit

import grammarcomp.equivalence.EquivalenceVerifier
import grammarcomp.grammar.CFGrammar.Grammar
import grammarcomp.grammar._
import grammarcomp.grammar.GrammarReaders._

object VerifyRewrite {
  private def prove(
      before: Grammar[String],
      after: Grammar[String],
      timeout: Int,
      useTestcases: Boolean): Option[Boolean] = {
    implicit val global = new GlobalContext()
    implicit val enumeration = new EnumerationContext()
    implicit val verification = new EquivalenceVerificationContext(
      printVerifcationFeedback = false,
      verificationTimeout = timeout,
      useTestcasesInVerification = useTestcases,
      testsForVerification = 50,
      maxSizeForVerification = 24)
    new EquivalenceVerifier(before, after).proveEquivalence()
  }

  def main(args: Array[String]): Unit = {
    if (args.toList == List("--version")) {
      println("EPFL GrammarComparison bridge 2")
    } else {
      require(args.length == 3, "Expected before.gram after.gram timeout-seconds")
      val timeout = args(2).toInt
      require(timeout > 0, "Expected a positive timeout")
      val before = readFromFile(args(0)).cfGrammar
      val after = readFromFile(args(1)).cfGrammar
      val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(timeout.toLong)
      // Testcase simplification can spend the budget enumerating words. Try
      // direct proof search first and reserve time for the heuristic on None.
      val verdict = prove(before, after, math.max(1, timeout / 2), useTestcases = false).orElse {
        val remaining = TimeUnit.NANOSECONDS.toSeconds(deadline - System.nanoTime()).toInt
        if (remaining > 0) prove(before, after, remaining, useTestcases = true)
        else None
      }
      verdict match {
        case Some(true) => println("EPFL: equivalent")
        case Some(false) => println("EPFL: different")
        case None => println("EPFL: unknown")
      }
    }
  }
}
