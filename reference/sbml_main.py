import sys
from sbml_parser import parser
from sbml_ast import SemanticError, print_ast

def main():
 if len(sys.argv)!=3: #args
  print("SYNTAX ERROR"); return

 mode,fname=sys.argv[1],sys.argv[2]

 try:
  with open(fname,encoding="utf-8") as f: program=f.read() #read
 except:
  print("SYNTAX ERROR"); return

 try:
  ast=parser.parse(program) #parse
 except SystemExit:
  return
 except:
  print("SYNTAX ERROR"); return

 if ast is None:
  print("SYNTAX ERROR"); return

 if mode=="-P":
  print_ast(ast); return

 if mode=="-E":
  try:
   ast.evaluate()
  except SemanticError:
   print("SEMANTIC ERROR")
  except:
   print("SEMANTIC ERROR")
  return

 print("SYNTAX ERROR") #mode

if __name__=="__main__":
 main()
